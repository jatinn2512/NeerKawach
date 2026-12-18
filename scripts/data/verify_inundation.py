"""Audit a stored run-backed P7 event against its source frames and ledgers."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.warp import transform_geom

from coupling_inputs import load_json, upstream
from inundation_inputs import select_event
from run_manifest import checksum


def verify(root, run):
    folder, manifest = upstream(root, "P7", run)
    for item in manifest["inputs"] + manifest["outputs"]:
        if checksum(root/item["path"]) != item["sha256"]:
            raise ValueError(f"Checksum mismatch: {item['path']}")
    folder = folder/"inundation"
    summary = load_json(folder/"metrics/p7_summary.json")
    source, frames, maximum, dem, _ = select_event(root, summary["source_run_id"])
    if source != manifest["source_event"] or any(summary[k] != v for k,v in source.items()):
        raise ValueError("Inconsistent source provenance")
    with rasterio.open(dem) as ds:
        valid = ds.read_masks(1) != 0
        grid = ds.crs, ds.transform, ds.shape
        area = abs(ds.transform.determinant) * ds.crs.linear_units_factor[1]**2

    def values(path):
        with rasterio.open(path) as ds:
            if grid != (ds.crs, ds.transform, ds.shape):
                raise ValueError(f"Grid mismatch: {path}")
            np.testing.assert_array_equal(ds.read_masks(1) != 0, valid)
            return ds.read(1)[valid].astype("float64")

    def footprint(path):
        payload = load_json(path)
        geometries = [transform_geom("EPSG:4326", grid[0], f["geometry"]) for f in payload["features"]]
        if not geometries:
            return np.zeros(valid.sum(), dtype=bool)
        mask = rasterize(geometries, out_shape=grid[2], transform=grid[1], dtype="uint8").astype(bool)
        if mask[~valid].any():
            raise ValueError("Vector footprint extends into NoData")
        return mask[valid]

    with (folder/"metrics/inundation_timeseries.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    stack = np.stack([values(f["path"]) for f in frames])
    if not np.isfinite(stack).all() or stack.min() < 0:
        raise ValueError("Invalid source depth")
    wet = stack >= summary["depth_threshold_m"]
    union = wet.any(axis=0)
    sample_times = np.array([f["sample_s"] for f in frames])
    seconds = np.array([f["weight_s"] for f in frames])
    rasters = folder/"rasters"
    for i,(row,state) in enumerate(zip(rows,frames,strict=True)):
        if row["timestamp"] != state["timestamp"] or float(row["elapsed_seconds"]) != state["sample_s"]:
            raise ValueError("Time series and source clock disagree")
        np.testing.assert_array_equal(values(rasters/f"depth_{i:04d}.tif"), stack[i])
        np.testing.assert_array_equal(footprint(folder/"vectors"/f"extent_{i:04d}.geojson"), wet[i])
        np.testing.assert_allclose(float(row["inundated_area_m2"]), wet[i].sum()*area, rtol=0, atol=1e-7)
        np.testing.assert_allclose(stack[i].sum()*area, state["storage"], rtol=6e-8, atol=1e-6)
        if state["baseline"] is not None:
            np.testing.assert_array_equal(stack[i], values(state["baseline"]))
    peak = stack.max(axis=0)
    np.testing.assert_array_equal(peak, values(maximum))
    np.testing.assert_array_equal(peak, values(rasters/"max_depth.tif"))
    np.testing.assert_array_equal(union, values(rasters/"max_extent.tif"))
    settings = next(c for c in manifest["configuration"].values()
                    if isinstance(c,dict) and "risk_classification" in c)
    classes = settings["risk_classification"]
    boundaries = [classes[k]["minimum_depth_m"] for k in ("shallow", "moderate", "deep")]
    np.testing.assert_array_equal(np.digitize(peak,boundaries), values(rasters/"max_risk_class.tif"))
    np.testing.assert_array_equal(union, footprint(folder/"vectors/max_extent.geojson"))
    np.testing.assert_array_equal(peak >= summary["hotspot_threshold_m"], footprint(folder/"vectors/hotspots.geojson"))
    np.testing.assert_array_equal(wet.T @ seconds, values(rasters/"duration.tif"))
    np.testing.assert_array_equal(np.where(union, sample_times[wet.argmax(axis=0)], -1),
                                  values(rasters/"first_exceedance.tif"))
    return dict(run_id=run, source=source["mapping_mode"], checked_states=len(frames),
                checked_outputs=len(manifest["outputs"]), ever_wet_cells=int(union.sum()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+")
    print(json.dumps([verify(Path(__file__).resolve().parents[2], r) for r in parser.parse_args().runs], indent=2))
