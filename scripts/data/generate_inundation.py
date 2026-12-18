"""Evaluate a validated P3 or P6 flood-depth series on its original grid."""

from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.features import geometry_mask, rasterize, shapes
from rasterio.warp import transform_geom

from inundation_inputs import select_event
from run_manifest import file_record, record_period, simulation_run, validation_results


ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "inundation.json"
STUDY_AREA_PATH = ROOT / "config" / "study_area.json"
SCRIPT_VERSION = "p7-inundation-2.0"
OUTPUT_NODATA = -9999.0
RISK_NODATA = 255


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def relative(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def timestamp_text(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def canonical_polygon(area: dict[str, Any]) -> dict[str, Any]:
    bbox = area["bbox"]
    return {
        "type": "Polygon",
        "coordinates": [[
            [bbox["min_lon"], bbox["min_lat"]],
            [bbox["max_lon"], bbox["min_lat"]],
            [bbox["max_lon"], bbox["max_lat"]],
            [bbox["min_lon"], bbox["max_lat"]],
            [bbox["min_lon"], bbox["min_lat"]],
        ]],
    }


def validate_config(config: dict[str, Any]) -> None:
    threshold = float(config["depth_threshold_m"])
    if not math.isfinite(threshold) or threshold <= 0:
        raise ValueError("P7 depth threshold must be finite and positive")
    classes = config["risk_classification"]
    names = ("none", "shallow", "moderate", "deep")
    lows = [float(classes[name]["minimum_depth_m"]) for name in names]
    if (set(classes) != set(names) or lows[:2] != [0., threshold] or
            not all(math.isfinite(x) for x in lows) or not all(x < y for x,y in zip(lows, lows[1:])) or
            any(classes[name]["code"] != i or classes[name]["maximum_depth_m_exclusive"] != high
                for i, (name, high) in enumerate(zip(names, [*lows[1:], None])))):
        raise ValueError("Inundation classes must be contiguous, increasing and start at the configured threshold")


def read_depth(path, spatial, expected_timestamp=None):
    with rasterio.open(path) as ds:
        if ds.count != 1 or (ds.crs, ds.transform, ds.shape) != (spatial["crs"], spatial["transform"], spatial["shape"]):
            raise ValueError(f"Depth grid mismatch: {path}")
        if expected_timestamp is not None and ds.tags().get("TIMESTAMP") != expected_timestamp:
            raise ValueError(f"Depth timestamp mismatch: {path}")
        values = ds.read(1).astype(np.float64)
        valid = ds.read_masks(1) != 0
        if not np.array_equal(valid, spatial["mask"]):
            raise ValueError(f"Depth mask mismatch: {path}")
        if not np.isfinite(values[valid]).all() or np.any(values[valid] < 0):
            raise ValueError(f"Invalid depth inside valid mask: {path}")
        return values


def threshold_state(values, valid, threshold, sample_s, weight_s, first, duration):
    wet = valid & (values >= threshold)
    first[wet & (first < 0)] = sample_s
    duration[wet] += weight_s
    return wet


def canonical_mask(area: dict[str, Any], spatial: dict[str, Any]) -> np.ndarray:
    source_geometry = canonical_polygon(area)
    projected_geometry = transform_geom(area["crs"], spatial["crs"], source_geometry, precision=3)
    return geometry_mask([projected_geometry], out_shape=spatial["shape"], transform=spatial["transform"], invert=True, all_touched=False)


def risk_class(depth: float, config: dict[str, Any]) -> tuple[str, int]:
    classes = config["risk_classification"]
    if depth < float(classes["shallow"]["minimum_depth_m"]):
        return "none", int(classes["none"]["code"])
    if depth < float(classes["moderate"]["minimum_depth_m"]):
        return "shallow", int(classes["shallow"]["code"])
    if depth < float(classes["deep"]["minimum_depth_m"]):
        return "moderate", int(classes["moderate"]["code"])
    return "deep", int(classes["deep"]["code"])


def write_raster(path: Path, source_profile: dict[str, Any], values: np.ndarray, nodata: float | int, tags: dict[str, Any], dtype: str) -> None:
    profile = source_profile.copy()
    profile.update(dtype=dtype, count=1, nodata=nodata, compress="deflate")
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", **profile) as dataset:
        dataset.write(values.astype(dtype), 1)
        dataset.update_tags(**{key: str(value) for key, value in tags.items()})


def extent_features(binary: np.ndarray, mask: np.ndarray, spatial: dict[str, Any], timestamp: str, threshold: float, phase="P6") -> list[dict[str, Any]]:
    features = []
    for geometry, value in shapes(binary.astype(np.uint8), mask=mask, transform=spatial["transform"]):
        if int(value) != 1:
            continue
        geographic = transform_geom(spatial["crs"], "EPSG:4326", geometry, precision=7)
        features.append({
            "type": "Feature",
            "properties": {
                "source_phase": phase,
                "timestamp": timestamp,
                "depth_threshold_m": threshold,
                "units": "inundated cell footprint",
            },
            "geometry": geographic,
        })
    return features


def write_extent(path: Path, features: list[dict[str, Any]], timestamp: str, threshold: float, source_files: list[str], phase="P6", provenance=None) -> None:
    payload = {
        "type": "FeatureCollection",
        "name": "bellandur_flood_extent",
        "crs": {"type": "name", "properties": {"name": "EPSG:4326"}},
        "properties": {**(provenance or {}), "source_phase": phase, "timestamp": timestamp, "depth_threshold_m": threshold, "source_files": source_files},
        "features": features,
    }
    write_json(path, payload)


def geometry_parts(geometry: dict[str, Any]) -> list[list[list[float]]]:
    if geometry["type"] == "LineString":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiLineString":
        return geometry["coordinates"]
    raise ValueError(f"Unsupported OSM road geometry: {geometry.get('type')}")


def projected_length(geometry: dict[str, Any], source_crs: str, target_crs: Any) -> float:
    projected = transform_geom(source_crs, target_crs, geometry, precision=3)
    length = 0.0
    for coordinates in geometry_parts(projected):
        for left, right in zip(coordinates, coordinates[1:]):
            length += math.hypot(float(right[0]) - float(left[0]), float(right[1]) - float(left[1]))
    return length


def build_road_records(roads: dict[str, Any], states: list[dict[str, Any]], spatial: dict[str, Any], domain_mask: np.ndarray, config: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    threshold = float(config["depth_threshold_m"])
    road_timeseries = []
    road_summary = []
    road_features = roads.get("features", [])
    seen_ids: set[str] = set()
    road_masks = {}
    for index, feature in enumerate(road_features):
        geometry = feature.get("geometry")
        if not geometry:
            continue
        road_id = str(feature.get("id") or feature.get("properties", {}).get("osm_id") or f"road_{index:05d}")
        if road_id in seen_ids:
            raise ValueError(f"Duplicate road identifier: {road_id}")
        seen_ids.add(road_id)
        projected_geometry = transform_geom("EPSG:4326", spatial["crs"], geometry, precision=3)
        road_mask = rasterize([(projected_geometry, 1)], out_shape=spatial["shape"], transform=spatial["transform"], fill=0, all_touched=True, dtype="uint8").astype(bool) & domain_mask
        road_masks[road_id] = (feature, projected_geometry, road_mask)
    for road_id, (feature, projected_geometry, road_mask) in road_masks.items():
        properties = feature.get("properties", {})
        timestamp_metrics = []
        peak_depth = 0.0
        peak_timestamp = None
        first_timestamp = None
        duration_seconds = 0.0
        for index, state in enumerate(states):
            values = state["array"][road_mask]
            maximum = float(np.max(values)) if values.size else 0.0
            affected = maximum >= threshold
            classification, _ = risk_class(maximum, config)
            if affected and first_timestamp is None:
                first_timestamp = state["timestamp"]
            if maximum > peak_depth:
                peak_depth = maximum
                peak_timestamp = state["timestamp"]
            if affected and index < len(states) - 1:
                duration_seconds += (states[index + 1]["datetime"] - state["datetime"]).total_seconds()
            timestamp_metrics.append({"timestamp": state["timestamp"], "max_intersecting_depth_m": maximum, "affected": affected, "risk_class": classification})
            road_timeseries.append({
                "timestamp": state["timestamp"],
                "road_id": road_id,
                "osm_id": properties.get("osm_id", ""),
                "name": properties.get("name", ""),
                "highway": properties.get("highway", ""),
                "max_intersecting_depth_m": maximum,
                "affected": affected,
                "risk_class": classification,
                "source_phase": "P6",
                "source_raster": relative(state["path"]),
            })
        road_summary.append({
            "road_id": road_id,
            "osm_id": properties.get("osm_id", ""),
            "name": properties.get("name", ""),
            "highway": properties.get("highway", ""),
            "length_m": projected_length(feature["geometry"], "EPSG:4326", spatial["crs"]),
            "affected": peak_depth >= threshold,
            "maximum_intersecting_depth_m": peak_depth,
            "first_inundation_timestamp": first_timestamp or "",
            "peak_inundation_timestamp": peak_timestamp or "",
            "duration_above_threshold_seconds": duration_seconds,
            "peak_risk_class": risk_class(peak_depth, config)[0],
            "source_phase": "P6",
            "depth_threshold_m": threshold,
            "road_elevation_used": False,
        })
    return road_timeseries, road_summary


def build_road_geojson(roads: dict[str, Any], summary_rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = {row["road_id"]: row for row in summary_rows}
    features = []
    for feature in roads.get("features", []):
        road_id = str(feature.get("id") or feature.get("properties", {}).get("osm_id"))
        row = metrics.get(road_id)
        if row is None:
            continue
        properties = dict(feature.get("properties", {}))
        properties.update({key: value for key, value in row.items() if key not in {"road_id", "osm_id", "name", "highway"}})
        properties["source_phase"] = "P6"
        features.append({"type": "Feature", "id": road_id, "properties": properties, "geometry": feature["geometry"]})
    return {"type": "FeatureCollection", "name": "bellandur_road_flood_impact", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}, "features": features}


def legacy_source(config):
    paths_by_name = {k: ROOT/v for k,v in config["legacy_fixture"].items() if k != "source_phase"}
    summary, balance = load_json(paths_by_name["source_summary"]), load_json(paths_by_name["source_water_balance"])
    if summary["validation_status"] != "PASS":
        raise ValueError("Archived P6 fixture failed validation")
    paths = sorted(paths_by_name["source_depth_directory"].glob("depth_*.tif"))
    steps = balance["surface_steps"]
    if not paths or len(paths) != len(steps):
        raise ValueError("Incomplete legacy P6 depth series")
    dt = summary["coupling_timestep_seconds"]
    frames = [dict(path=path, timestamp=row["timestamp"], sample_s=i*dt, interval_start_s=i*dt,
                   weight_s=dt if i < len(steps)-1 else 0, baseline=None, storage=row["step"]["final_storage_m3"])
              for i, (path, row) in enumerate(zip(paths, steps))]
    source = dict(source_phase="P6", source_run_id=summary["run_id"], mapping_mode="legacy-provisional-fixture",
                  historical=False, rainfall_source="synthetic_test", clock="synthetic UTC")
    return source, frames, paths_by_name["source_max_depth_raster"], paths[0], [paths_by_name["source_summary"], paths_by_name["source_water_balance"], paths_by_name["source_max_depth_raster"], paths_by_name["road_source"], *paths]


def run(source_run=None, config_path=None):
    run_id = str(uuid4())
    folder = ROOT/"data/runs"/run_id/"inundation"
    config_path = (config_path or CONFIG_PATH).resolve()
    with simulation_run(ROOT, "P7", [], [folder], [config_path, STUDY_AREA_PATH], run_id=run_id) as manifest:
        manifest["configuration"]["requested_source_run"] = source_run
        config = load_json(config_path)
        validate_config(config)
        source, frames, maximum, template, files = select_event(ROOT, source_run) if source_run else legacy_source(config)
        manifest["inputs"].extend(file_record(ROOT, path) for path in files)
        manifest["source_event"] = source
        summary = evaluate(folder, run_id, config, source, frames, maximum, template, legacy=source_run is None)
        manifest["configuration"]["duration_seconds"] = sum(f["weight_s"] for f in frames)
        if not source["historical"]:
            record_period(manifest, [frames[0]["timestamp"], frames[-1]["timestamp"]], frames[-1]["weight_s"])
        validation_results(manifest, {"spatial_and_temporal_checks_passed": True})
        return summary


def evaluate(folder, run_id, config, source, frames, source_max, template, legacy=False):
    with rasterio.open(template) as ds:
        spatial = dict(profile=ds.profile, transform=ds.transform, crs=ds.crs, shape=ds.shape, mask=ds.read_masks(1) != 0)
    if str(spatial["crs"]) != config["provenance"]["source_crs"]:
        raise ValueError("Unsupported source CRS")
    valid = spatial["mask"].copy()
    if legacy:
        valid &= canonical_mask(load_json(STUDY_AREA_PATH), spatial)
    affine = spatial["transform"]
    area = abs(affine.a*affine.e-affine.b*affine.d) * spatial["crs"].linear_units_factor[1]**2
    if not np.any(valid) or not math.isfinite(area) or area <= 0:
        raise ValueError("Empty or invalid source grid")
    threshold = float(config["depth_threshold_m"])
    phase = source["source_phase"]
    tags = dict(SOURCE_PHASE=phase, SOURCE_RUN_ID=source["source_run_id"], RUN_ID=run_id,
                MAPPING_MODE=source["mapping_mode"], DEPTH_THRESHOLD_M=threshold, CLOCK=source["clock"])
    raster_dir, vector_dir, metrics = folder/"rasters", folder/"vectors", folder/"metrics"
    first = np.full(valid.shape, -1., dtype=np.float64)
    duration = np.zeros(valid.shape, dtype=np.float64)
    peak = np.zeros(valid.shape, dtype=np.float64)
    rows, road_states = [], []
    largest_volume_error = 0.

    def product(name, values, units, dtype="float32", nodata=OUTPUT_NODATA, **extra):
        path = raster_dir/(name+".tif")
        write_raster(path, spatial["profile"], np.where(valid, values, nodata), nodata,
                     dict(tags, PRODUCT=name, UNITS=units, **extra), dtype)
        return relative(path)

    def polygons(name, mask, label, level, sources):
        path = vector_dir/(name+".geojson")
        features = extent_features(mask, valid, spatial, label, level, phase)
        write_extent(path, features, label, level, sources, phase, source)
        return relative(path)

    for i, state in enumerate(frames):
        values = read_depth(state["path"], spatial, state["timestamp"])
        if state["baseline"] is not None:
            baseline = read_depth(state["baseline"], spatial)
            if not np.array_equal(values[valid], baseline[valid]):
                raise ValueError("Inactive coupling disagrees with standalone P3 depths")
        # P3/P6 ledger storage uses float64; the saved depth values are float32.
        volume = float(values[spatial["mask"]].sum()*area)
        difference = abs(volume-state["storage"])
        if not math.isfinite(difference) or difference > 1e-6 + abs(state["storage"])*np.finfo(np.float32).eps/2:
            raise ValueError(f"Depth volume disagrees with source storage at state {i}")
        largest_volume_error = max(difference, largest_volume_error)
        label = state["timestamp"]
        wet = threshold_state(values, valid, threshold, state["sample_s"], state["weight_s"], first, duration)
        np.maximum(peak, values, out=peak, where=valid)
        product(f"depth_{i:04d}", values, "m", TIMESTAMP=label, SOURCE_FILE=relative(state["path"]))
        polygons(f"extent_{i:04d}", wet, label, threshold, [relative(state["path"])])
        count = int(wet.sum())
        rows.append(dict(timestamp=label, elapsed_seconds=state["sample_s"], represented_seconds=state["weight_s"],
                         represented_interval_start_seconds=state["interval_start_s"],
                         inundated_area_m2=count*area, inundated_cell_count=count,
                         maximum_flood_depth_m=float(values[valid].max()), depth_threshold_m=threshold,
                         grid_storage_m3=volume, upstream_storage_m3=state["storage"], source_phase=phase,
                         mapping_mode=source["mapping_mode"], source_raster=relative(state["path"])))
        if legacy:
            road_states.append(dict(state, array=values, datetime=parse_timestamp(label)))
    if not np.array_equal(read_depth(source_max, spatial)[valid], peak[valid]):
        raise ValueError("Event maximum raster disagrees with source frames")
    union = valid & (peak >= threshold)
    if not np.array_equal(first >= 0, union):
        raise ValueError("First exceedances disagree with event footprint")
    seconds = sum(f["weight_s"] for f in frames)
    area_time = sum(r["inundated_area_m2"]*r["represented_seconds"] for r in rows)
    if np.any(duration > seconds) or not math.isclose(float(duration.sum()*area), area_time, abs_tol=1e-6):
        raise ValueError("Inundation duration and time series disagree")
    classes = config["risk_classification"]
    risk = np.zeros(valid.shape, dtype=np.uint8)
    for name in ("shallow", "moderate", "deep"):
        item = classes[name]
        risk[valid & (peak >= item["minimum_depth_m"])] = item["code"]
    deep = classes["deep"]["minimum_depth_m"]
    paths = [relative(f["path"]) for f in frames]
    outputs = dict(maximum_depth_raster=product("max_depth", peak, "m"),
                   risk_class_raster=product("max_risk_class", risk, "class code", "uint8", RISK_NODATA),
                   extent_raster=product("max_extent", union, "0/1", "uint8", RISK_NODATA),
                   duration_raster=product("duration", duration, "s", "float64"),
                   first_exceedance_raster=product("first_exceedance", first, "s", "float64", NEVER_EXCEEDED=-1),
                   maximum_extent_vector=polygons("max_extent", union, "maximum_over_time", threshold, paths),
                   hotspots=polygons("hotspots", valid & (peak >= deep), "maximum_over_time", deep, paths))
    if legacy:
        roads = load_json(ROOT/config["legacy_fixture"]["road_source"])
        series, totals = build_road_records(roads, road_states, spatial, valid, config)
        for name, records in (("road_impact_timeseries", series), ("road_impact_summary", totals)):
            write_csv(folder/"roads"/(name+".csv"), records, list(records[0]))
        write_json(folder/"roads/road_impacts.geojson", build_road_geojson(roads, totals))
    area_csv = metrics/"inundation_timeseries.csv"
    write_csv(area_csv, rows, list(rows[0]))
    outputs["inundation_timeseries"] = relative(area_csv)
    wettest = max(rows, key=lambda r:r["inundated_area_m2"])
    deepest = max(rows, key=lambda r:r["maximum_flood_depth_m"])
    summary = dict(run_id=run_id, processing_script=SCRIPT_VERSION, **source, outputs=outputs,
                   depth_threshold_m=threshold, threshold_status=config["threshold_status"],
                   valid_cells=int(valid.sum()), nodata_cells=int((~valid).sum()), cell_area_m2=area,
                   timestamps=[r["timestamp"] for r in rows], event_seconds=seconds,
                   maximum_flood_depth=dict(value_m=deepest["maximum_flood_depth_m"], timestamp=deepest["timestamp"]),
                   maximum_inundated_area=dict(value_m2=wettest["inundated_area_m2"], timestamp=wettest["timestamp"]),
                   ever_inundated_area_m2=float(union.sum()*area), maximum_duration_seconds=float(duration.max()),
                   hotspot_threshold_m=deep, hotspot_area_m2=float((valid & (peak >= deep)).sum()*area),
                   area_time_m2_seconds=area_time, max_raster_ledger_difference_m3=largest_volume_error,
                   validation_evidence="numerical and spatial consistency", field_validation="unavailable",
                   final_state=rows[-1])
    write_json(metrics/"p7_summary.json", summary)
    write_json(folder/"metadata/p7_provenance.json", dict(source, source_files=paths, maximum=relative(source_max),
               grid_template=relative(template), crs=str(spatial["crs"]), transform=list(affine), outputs=outputs))
    write_json(metrics/"p7_validation.json", dict(test_status="PASS", states_checked=len(rows),
               maximum_raster_matches_time_series=True, storage_checked=True, field_validation="unavailable",
               standalone_p3_frames_compared=sum(f["baseline"] is not None for f in frames)))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", help="Successful P3 or P6 UUID. Omit to reproduce the archived fixture.")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    result = run(args.source_run, args.config)
    print(json.dumps({"run_id": result["run_id"], "source": result["source_run_id"],
                      "mode": result["mapping_mode"], "peak_m": result["maximum_flood_depth"]["value_m"]}))
