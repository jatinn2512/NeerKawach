"""Independently verify stored P6 checksums, raster states and paired exchange ledgers."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import rasterio

from coupling_inputs import load_json
from run_manifest import checksum


def verify_component_intervals(root, results, summary, balance, limits):
    """Reconstruct each 300 s balance from the separate node and link sample tables."""
    assessment = load_json(root/"data/runs"/summary["p5_run_id"]/"metadata/component_assessment.json")
    groups = [c for c in assessment["components"] if c["status"] == "simulated"]
    nodes = {n:c["component_id"] for c in groups for n in c["node_ids"]}
    links = {k:c["component_id"] for c in groups for k in c["link_ids"]}
    outfall = nodes[assessment["outfall_candidate"]]
    ends = [w["end"] for w in balance["exchange_steps"]]
    end_set = set(ends)
    flux, storage = defaultdict(lambda: [0., 0.]), defaultdict(float)
    window = 0
    with (results/"swmm_node_timeseries.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            stamp = row["timestamp"]
            while window < len(ends) and stamp > ends[window]:
                window += 1
            key = nodes[row["node_id"]]
            values = flux[ends[window],key]
            values[0] += float(row["lateral_inflow_volume_m3"])
            values[1] += float(row["flooding_volume_m3"])
            if stamp in end_set:
                storage[stamp,key] += float(row["volume_m3"])
    with (results/"swmm_link_timeseries.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["timestamp"] in end_set:
                storage[row["timestamp"],links[row["link_id"]]] += float(row["volume_m3"])
    totals = balance["hydraulic_components"]
    previous = {c["component_id"]:c["initial_storage_m3"] for c in totals}
    cumulative = defaultdict(float)
    admitted = defaultdict(float)
    opening = previous.copy()
    exceedances = set()
    interval_exceedances = set()
    seen = set()
    discharge = 0.
    with (root/balance["component_intervals"]).open(newline="") as stream:
        for row in csv.DictReader(stream):
            stamp, key = pair = row["end"], row["component_id"]
            if pair not in storage or pair in seen:
                raise ValueError("Missing or duplicate hydraulic component sample")
            seen.add(pair)
            q,f = flux[pair]
            boundary = float(row["outfall_m3"])
            if key != outfall and boundary != 0:
                raise ValueError("External discharge assigned to a closed component")
            discharge += boundary
            end = storage[pair]
            residual = previous[key]+q-f-boundary-end
            cumulative[key] += residual
            actual = [float(row[name]) for name in ("admitted_m3","flooding_m3","initial_storage_m3",
                       "final_storage_m3","residual_m3","cumulative_residual_m3")]
            expected = [q,f,previous[key],end,residual,cumulative[key]]
            admitted[key] += q
            limit = max(limits["mass_balance_tolerance_m3"],
                        (opening[key]+admitted[key])*limits["solver_continuity_limit_percent"]/100)
            if abs(cumulative[key]) > limit:
                exceedances.add(key)
            if "interval_limit_m3" in row:
                interval_limit = max(limits["mass_balance_tolerance_m3"],
                                     (previous[key]+q)*limits["solver_continuity_limit_percent"]/100)
                np.testing.assert_allclose(float(row["interval_limit_m3"]), interval_limit, rtol=0, atol=1e-8)
                if abs(residual) > interval_limit:
                    interval_exceedances.add(key)
            if not np.allclose([*actual, float(row["cumulative_limit_m3"])], [*expected, limit],
                               rtol=0, atol=1e-6):
                raise ValueError(f"Component interval disagrees with hydraulic samples: {pair}")
            previous[key] = end
    if len(seen) != len(ends)*len(groups):
        raise ValueError("Incomplete component interval table")
    if sorted(exceedances) != summary["hydraulic_qualification"]["local_continuity_exceedances"]:
        raise ValueError("Reported component exceedances disagree with hydraulic samples")
    qualification = summary["hydraulic_qualification"]
    if "interval_continuity_exceedances" in qualification:
        if sorted(interval_exceedances) != qualification["interval_continuity_exceedances"]:
            raise ValueError("Reported single-interval exceedances disagree with hydraulic samples")
    np.testing.assert_allclose(discharge,balance["swmm_solver"]["outfall_m3"],rtol=0,atol=1e-6)
    for c in totals:
        np.testing.assert_allclose(cumulative[c["component_id"]],c["residual_m3"],rtol=0,atol=1e-6)
    return len(seen)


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
    intervals = 0
    if "component_intervals" in balance:
        limits = manifest["configuration"]["coupling_model"]["validation"]
        intervals = verify_component_intervals(root, results, summary, balance, limits)
        # Rebuild external terms from the upstream rainfall/loss ledger and flood CSV.
        # A surface-to-drain transfer appears in neither external term.
        with (results/"swmm_to_surface_timeseries.csv").open(newline="") as stream:
            external_flood = sum(float(r["unmapped_overflow_volume_m3"]) for r in csv.DictReader(stream))
        forcing = sum(r["rainfall_input_m3"]-r["coefficient_loss_m3"]-r["infiltration_loss_m3"]
                      for r in p3["time_series"])
        surface = balance["surface_steps"]
        surface_change = surface[-1]["step"]["final_storage_m3"] - surface[0]["step"]["initial_storage_m3"]
        drainage_change = sum(c["final_storage_m3"]-c["initial_storage_m3"] for c in balance["hydraulic_components"])
        native = balance["swmm_solver"]
        residual = (forcing + native["other_inflows_m3"] - sum(r["boundary_outflow_m3"] for r in surface)
                    - external_flood - native["outfall_m3"] - native["evaporation_and_seepage_m3"]
                    - surface_change - drainage_change)
        np.testing.assert_allclose([summary["raw_global_balance_residual_m3"], balance["coupled_domain"]["residual_m3"]],
                                   residual, atol=1e-6, rtol=0)
        depths = values[mask]
        area = abs(grid[1].determinant)
        rounding = area * np.spacing(depths).sum(dtype=np.float64) / 2
        np.testing.assert_allclose(area * depths.sum(dtype=np.float64), surface[-1]["step"]["final_storage_m3"],
                                   atol=rounding+1e-8, rtol=0)
    return {"run": run, "status": manifest["status"], "component_intervals_checked": intervals,
            "states_checked": len(balance["surface_steps"]),
            "valid_cells": int(mask.sum()), "nodata_cells": int((~mask).sum()),
            "output_files": len(manifest["outputs"]), "admitted_m3": admitted,
            "standalone_frames_compared": p3["steps"] if verified_only else 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+")
    args = parser.parse_args()
    print(json.dumps([verify(Path(__file__).resolve().parents[2], run) for run in args.runs], indent=2))
