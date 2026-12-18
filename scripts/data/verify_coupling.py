"""Independently verify stored P6 checksums, raster states and paired exchange ledgers."""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
import rasterio

from coupling_inputs import load_json
from run_manifest import checksum


def verify(root, run):
    folder = root / "data/runs" / run
    manifest = load_json(folder/"manifest.json")
    if manifest["stage"] != "P6" or manifest["run_id"] != run:
        raise ValueError("Expected a P6 run")
    for record in manifest["inputs"] + manifest["outputs"]:
        if checksum(root / record["path"]) != record["sha256"]:
            raise ValueError(f"Changed file: {record['path']}")
    results = folder/"coupling/results"
    summary = load_json(results/"coupling_summary.json")
    balance = load_json(results/"coupling_water_balance.json")
    p3 = load_json(root/"data/runs"/summary["p3_run_id"]/"results/summary.json")
    verified_only = summary["mapping_mode"] == "verified-only"
    with rasterio.open(root/p3["coupling_input"]["dem"]) as dem:
        mask = dem.read_masks(1) != 0
        grid = dem.crs, dem.transform, dem.shape
        maxima = np.zeros(mask.sum(), dtype=np.float32)
    for i, state in enumerate(balance["surface_steps"]):
        with rasterio.open(results/"coupled_surface_depth"/f"depth_{i:04d}.tif") as ds:
            if (ds.crs, ds.transform, ds.shape) != grid or not np.array_equal(ds.read_masks(1) != 0, mask):
                raise ValueError(f"Grid or mask changed at state {i}")
            values = ds.read(1)
            if not np.isfinite(values[mask]).all() or np.any(values[mask] < 0):
                raise ValueError(f"Invalid surface depth at state {i}")
            if verified_only:
                reference = p3["time_series"][min(i, p3["steps"]-1)]
                with rasterio.open(root/reference["depth_file"]) as baseline:
                    np.testing.assert_array_equal(values, baseline.read(1))
            maxima = np.maximum(maxima, values[mask])
    with rasterio.open(results/"coupled_max_depth.tif") as ds:
        np.testing.assert_array_equal(ds.read_masks(1) != 0, mask)
        np.testing.assert_array_equal(ds.read(1)[mask], maxima)
    with (results/"surface_to_swmm_timeseries.csv").open(newline="") as stream:
        reserved = admitted = refunds = 0.
        for row in csv.DictReader(stream):
            volume = float(row["transfer_volume_m3"])
            bounds = [float(row[key]) for key in ("pre_transfer_surface_water_m3",
                      "configured_transfer_limit_m3", "remaining_node_capacity_before_m3")]
            if not 0 <= volume <= min(bounds) + 1e-9:
                raise ValueError("Invalid surface reservation")
            reserved += volume
            admitted += float(row["native_admitted_m3"])
            refunds += float(row["final_refund_m3"])
    reported = balance["drainage_domain"]["generated_inflow_m3"]
    if max(abs(reserved-refunds-admitted), abs(admitted-reported)) > 1e-6:
        raise ValueError("Transfer CSV and SWMM disagree")
    return {"run": run, "status": manifest["status"], "states_checked": len(balance["surface_steps"]),
            "valid_cells": int(mask.sum()), "nodata_cells": int((~mask).sum()),
            "output_files": len(manifest["outputs"]), "admitted_m3": admitted,
            "standalone_frames_compared": p3["steps"] if verified_only else 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+")
    args = parser.parse_args()
    print(json.dumps([verify(Path(__file__).resolve().parents[2], run) for run in args.runs], indent=2))
