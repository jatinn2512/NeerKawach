"""Intersect P8 physical road segments with the native grid of a published P7 run."""
import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.warp import transform

from coupling_inputs import attested, load_json, upstream
from generate_inundation import geometry_parts, write_csv, write_json
from route_flood_safe import ENDPOINT_TOLERANCE_M, haversine_m, load_graph
from run_manifest import simulation_run, validation_results


ROOT = Path(__file__).resolve().parents[2]
STAGE = "P7-P8-road-interface"


@dataclass
class Event:
    run_id: str
    source: dict
    settings: dict
    frames: list
    maximum_path: Path
    crs: CRS
    affine: object
    valid: np.ndarray
    maximum: np.ndarray


def check_tags(ds, path, run_id, source, extra):
    expected = dict(PRODUCT=path.stem, UNITS="m", RUN_ID=run_id,
                    SOURCE_RUN_ID=source["source_run_id"], SOURCE_PHASE=source["source_phase"], **extra)
    tags = ds.tags()
    if (ds.count != 1 or ds.scales != (1.,) or ds.offsets != (0.,)
            or any(tags.get(k) != v for k, v in expected.items())):
        raise ValueError(f"Invalid depth product, units or lineage: {path}")


def depths(ds, valid):
    values = ds.read(1).astype("float64")
    if not np.isfinite(values[valid]).all() or np.any(values[valid] < 0):
        raise ValueError(f"Invalid simulated depth: {ds.name}")
    return values


def load_event(root, run_id):
    folder, manifest = upstream(root, "P7", run_id)
    base = folder / "inundation"

    def product(name):
        return attested(root, manifest, base / name, "outputs")

    summary = load_json(product("metrics/p7_summary.json"))
    validation = load_json(product("metrics/p7_validation.json"))
    provenance = load_json(product("metadata/p7_provenance.json"))
    source = manifest["source_event"]
    if (summary["run_id"] != run_id or validation["test_status"] != "PASS" or
            any(summary[k] != v or provenance[k] != v for k, v in source.items())):
        raise ValueError("P7 validation or source lineage mismatch")
    products = {"maximum_depth_raster": "rasters/max_depth.tif",
                "inundation_timeseries": "metrics/inundation_timeseries.csv"}
    for key, name in products.items():
        expected = (base / name).relative_to(root).as_posix()
        if summary["outputs"][key] != expected or provenance["outputs"][key] != expected:
            raise ValueError(f"P7 output reference mismatch: {key}")
    with product("metrics/inundation_timeseries.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    labels = [r["timestamp"] for r in rows]
    if (not rows or labels != summary["timestamps"] or len(set(labels)) != len(rows)
            or validation["states_checked"] != len(rows)
            or [r["source_raster"] for r in rows] != provenance["source_files"]):
        raise ValueError("Incomplete or inconsistent P7 frame series")
    end, previous = 0., -1.
    frames = []
    for i, row in enumerate(rows):
        start, sample, seconds = (float(row[k]) for k in
                                  ("represented_interval_start_seconds", "elapsed_seconds", "represented_seconds"))
        if (not all(map(math.isfinite, (start, sample, seconds))) or start != end or sample <= previous
                or seconds < 0 or (seconds == 0 and i != len(rows)-1) or sample not in (start, start+seconds)):
            raise ValueError("Inconsistent P7 represented intervals")
        end, previous = start+seconds, sample
        frames.append((product(f"rasters/depth_{i:04d}.tif"), row))
    if end != summary["event_seconds"]:
        raise ValueError("Incomplete P7 event duration")
    maximum = product("rasters/max_depth.tif")
    with rasterio.open(maximum) as ds:
        check_tags(ds, maximum, run_id, source, {})
        crs, affine = ds.crs, ds.transform
        if (not crs or not crs.is_projected or str(crs) != provenance["crs"]
                or not all(map(math.isfinite, affine)) or affine.is_degenerate
                or list(affine) != provenance["transform"]):
            raise ValueError("Invalid P7 projected grid or transform")
        valid = ds.read_masks(1) != 0
        cell_area = abs(affine.determinant) * crs.linear_units_factor[1]**2
        if (not valid.any() or valid.sum() != summary["valid_cells"] or (~valid).sum() != summary["nodata_cells"]
                or not math.isclose(cell_area, summary["cell_area_m2"])):
            raise ValueError("P7 grid resolution or domain mismatch")
        peak = depths(ds, valid)
    settings, = [c for c in manifest["configuration"].values() if isinstance(c, dict) and "risk_classification" in c]
    if settings["depth_threshold_m"] != summary["depth_threshold_m"]:
        raise ValueError("P7 threshold configuration and summary disagree")
    return Event(run_id, source, settings, frames, maximum, crs, affine, valid, peak)


def frame_values(event):
    peak = np.zeros_like(event.maximum)
    for path, row in event.frames:
        with rasterio.open(path) as ds:
            check_tags(ds, path, event.run_id, event.source, dict(TIMESTAMP=row["timestamp"], SOURCE_FILE=row["source_raster"]))
            if ((ds.crs, ds.transform, ds.shape) != (event.crs, event.affine, event.valid.shape)
                    or not np.array_equal(ds.read_masks(1) != 0, event.valid)):
                raise ValueError(f"P7 frame grid or domain mask mismatch: {path}")
            values = depths(ds, event.valid)
        np.maximum(peak, values, out=peak, where=event.valid)
        yield path, row, values
    if not np.array_equal(peak[event.valid], event.maximum[event.valid]):
        raise ValueError("P7 maximum disagrees with depth frames")


def cell_lengths(points, affine, shape, metres_per_unit=1.):
    """Partition each chord at grid lines. Midpoints identify half-open pixel ownership."""
    height, width = shape
    inverse = ~affine
    pixels = [inverse * point for point in points]
    lengths = defaultdict(float)
    for a, b, left, right in zip(points, points[1:], pixels, pixels[1:]):
        length = math.dist(a, b) * metres_per_unit
        if not math.isfinite(length):
            raise ValueError("Non-finite projected road length")
        if length == 0:
            continue
        cuts = {0., 1.}
        for start, stop, limit in zip(left, right, (width, height)):
            if start != stop:
                low, high = sorted((start, stop))
                for line in range(max(0, math.floor(low)+1), min(limit+1, math.ceil(high))):
                    cuts.add((line-start)/(stop-start))
        cuts = sorted(cuts)
        for lo, hi in zip(cuts, cuts[1:]):
            t = (lo+hi)/2
            col, row = (math.floor(x+t*(y-x)) for x, y in zip(left, right))
            key = (row, col) if 0 <= row < height and 0 <= col < width else (None, None)
            lengths[key] += length*(hi-lo)
    if not lengths:
        raise ValueError("Zero-length road segment")
    return lengths


def road_segments(roads, graph):
    consumed = set()
    for way in roads["features"]:
        props = way["properties"]
        way_id = str(props["osm_id"])
        if way["id"] != f"way/{way_id}":
            raise ValueError("P8 OSM feature ID mismatch")
        geometry = way.get("geometry")
        if not geometry or not geometry.get("coordinates"):
            raise ValueError(f"Missing geometry for P8 way {way_id}")
        for index, coords in enumerate(geometry_parts(geometry)):
            segment = f"{way_id}_{index}"
            if (len(coords) < 2 or any(len(p) != 2 or not (-180 <= p[0] <= 180 and -90 <= p[1] <= 90)
                                       for p in coords)):
                raise ValueError(f"Invalid geographic polyline for {segment}")
            forward = graph.edges.get(segment)
            if forward is None or segment in consumed:
                raise ValueError(f"Missing or duplicate P8 segment {segment}")
            directions = [forward]
            if segment+"_reverse" in graph.edges:
                reverse = graph.edges[segment+"_reverse"]
                if (reverse.source, reverse.target) != (forward.target, forward.source):
                    raise ValueError(f"Inconsistent reverse topology for {segment}")
                directions.append(reverse)
            topology = []
            for edge in directions:
                if (edge.road_id != way["id"] or edge.geometry_issue or len(edge.geometry) != len(coords)
                        or not any(all(haversine_m(p, q) <= ENDPOINT_TOLERANCE_M for p, q in zip(coords, line))
                                   for line in (edge.geometry, edge.geometry[::-1]))):
                    raise ValueError(f"GraphML and GeoJSON geometry disagree for {edge.edge_id}")
                topology.append(dict(edge_id=edge.edge_id, source_node=edge.source, target_node=edge.target))
                consumed.add(edge.edge_id)
            yield dict(type="Feature", id=segment, geometry=dict(type="LineString", coordinates=coords),
                       properties=dict(props, road_id=way["id"], segment_index=index, directed_edges=topology))
    if consumed != graph.edges.keys():
        raise ValueError("Unmatched P8 GraphML edges")


def integrate(root, p7_id):
    folder, _ = upstream(root, "P7", p7_id)
    config_path = root/"config/routing.json"
    config = load_json(config_path)
    graph_path, roads_path = (root/config[k] for k in ("source_road_graph", "source_road_geojson"))
    meta_path = roads_path.with_name("metadata.json")
    run = str(uuid4())
    out = root/"data/runs"/run/"interface"
    with simulation_run(root, STAGE, [folder/"manifest.json", roads_path, graph_path, meta_path], [out],
                        [config_path], run_id=run) as record:
        event = load_event(root, p7_id)
        for _ in frame_values(event):
            pass
        roads, meta = load_json(roads_path), load_json(meta_path)
        road_crs = CRS.from_user_input(meta["crs"])
        declared = roads.get("crs", {}).get("properties", {}).get("name", road_crs)
        if (road_crs != CRS.from_epsg(4326) or road_crs != CRS.from_user_input(declared)
                or road_crs != CRS.from_user_input(config["provenance"]["road_graph_crs"])):
            raise ValueError("Incompatible P8 road CRS")
        graph = load_graph(graph_path)
        segments = list(road_segments(roads, graph))
        rows = []
        for feature in segments:
            x, y = zip(*feature["geometry"]["coordinates"])
            points = list(zip(*transform(road_crs, event.crs, x, y)))
            lengths = cell_lengths(points, event.affine, event.valid.shape, event.crs.linear_units_factor[1])
            whole_length = math.fsum(math.dist(a, b) for a, b in zip(points, points[1:])) * event.crs.linear_units_factor[1]
            if not math.isclose(math.fsum(lengths.values()), whole_length, rel_tol=1e-12):
                raise ValueError(f"Cell intersections do not conserve length for {feature['id']}")
            # Use the same partition for subsequent fraction numerators and denominators.
            feature["properties"]["segment_length_m"] = math.fsum(lengths.values())
            for (row, col), length in lengths.items():
                domain = "outside" if row is None else "valid" if event.valid[row, col] else "nodata"
                rows.append(dict(segment_id=feature["id"], row=row, col=col, domain=domain, length_m=length))
        write_csv(out/"intersections.csv", rows, list(rows[0]))
        write_json(out/"segments.geojson", dict(type="FeatureCollection", features=segments))
        with rasterio.open(event.maximum_path) as ds:
            record["grid"] = dict(crs=str(ds.crs), affine=list(ds.transform)[:6], resolution=list(ds.res),
                                  bounds=list(ds.bounds), shape=list(ds.shape), valid_cells=int(event.valid.sum()))
        record.update(p7_run_id=p7_id, source_event=event.source, road_source=meta["source"],
                      way_count=len(roads["features"]), node_count=len(graph.nodes), directed_edge_count=len(graph.edges),
                      segment_count=len(segments), frame_count=len(event.frames),
                      first_sample=event.frames[0][1]["timestamp"], last_sample=event.frames[-1][1]["timestamp"])
        validation_results(record, dict(p7_frames_and_maximum_verified=True, p8_segment_join_complete=True))
    return run


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--p7-run", required=True)
    print(json.dumps(dict(interface_run=integrate(ROOT, cli.parse_args().p7_run))))
