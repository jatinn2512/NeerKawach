"""Exercise the run-backed P6 pipeline including actual P3, P4 and SWMM execution."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import numpy as np
import pytest
import rasterio

import run_coupling as p6
from coupling_inputs import attested, interval_clock, interval_excess, load_json, resolve
from run_manifest import checksum
from run_surface_routing import run as run_surface
from run_swmm import run_simulation
from verify_coupling import verify


@pytest.fixture(scope="module")
def upstream_runs():
    root = p6.ROOT
    audit = subprocess.check_output([sys.executable, str(root/"scripts/data/build_drainage_network.py"),
                                     "--validate-only"], text=True).strip()
    drainage = run_simulation(15, Path(audit).parents[1].name)["summary"]
    surface = run_surface(argparse.Namespace(rainfall_timestep_seconds=None))
    return surface, drainage["run_id"]


def test_verified_only_reproduces_each_standalone_depth(upstream_runs):
    surface, drainage = upstream_runs
    result = p6.run_coupling(surface["run_id"], drainage)
    assert result["validation"]["test_status"] == "PASS"
    summary = result["summary"]
    assert summary["candidate_count"] == 15
    assert summary["verified_connections"] == summary["surface_cells_participating"] == 0
    assert summary["total_surface_to_drainage_transfer_m3"] == 0
    folder = p6.ROOT / summary["outputs"]["coupled_surface_depth"]
    for row in surface["time_series"]:
        with rasterio.open(p6.ROOT/row["depth_file"]) as reference, rasterio.open(
                folder / f"depth_{row['index']:04d}.tif") as coupled:
            np.testing.assert_array_equal(coupled.read_masks(1), reference.read_masks(1))
            np.testing.assert_array_equal(coupled.read(1), reference.read(1))
    manifest = load_json(p6.ROOT / "data/runs" / summary["run_id"] / "manifest.json")
    assert manifest["status"] == "succeeded" and manifest["configuration"]["p5_run"] == drainage
    assert all(checksum(p6.ROOT / item["path"]) == item["sha256"] for item in manifest["outputs"])


def test_provisional_exchange_is_funded_and_settled(upstream_runs):
    surface, drainage = upstream_runs
    result = p6.run_coupling(surface["run_id"], drainage, "provisional-benchmark")
    summary = result["summary"]
    assert summary["surface_cells_participating"] == 14 and summary["verified_connections"] == 0
    balance = load_json(p6.ROOT / summary["outputs"]["coupling_water_balance"])
    assert verify(p6.ROOT, summary["run_id"])["states_checked"] == surface["steps"] + 1
    assert balance["drainage_domain"]["generated_inflow_m3"] > 0
    for direction in ("capture", "overflow"):
        assert abs(balance["exchange"][direction]["residual_m3"]) < 1e-6
    components = balance["hydraulic_components"]
    assert len(components) == 31 and sum(row["outfall_m3"] > 0 for row in components) <= 1
    assert sum(row["residual_m3"] for row in components) == pytest.approx(
        balance["swmm_solver"]["native_volume_budget"]["residual_m3"], abs=1e-6)
    assert result["validation"]["component_residuals_reconcile"]
    assert result["validation"]["transfer_within_node_capacity"]
    assert result["validation"]["each_exchange_within_tolerance"]
    assert result["validation"]["native_and_coupled_ledgers_reconcile"]
    assert result["validation"]["native_solver_continuity_within_limit"] == (
        abs(summary["swmm_solver_continuity_error_percent"]) <= 1)


@pytest.mark.parametrize("fault", ["destination", "duplicate", "provenance", "geometry"])
def test_bad_candidates_fail_before_exchange(upstream_runs, tmp_path, fault):
    surface, drainage = upstream_runs
    paths = resolve(p6.ROOT, surface["run_id"], drainage)
    collection = load_json(paths["connections"])
    first = collection["features"][0]
    if fault == "duplicate":
        collection["features"].append(first)
    elif fault == "geometry":
        first["geometry"]["coordinates"].reverse()
    elif fault == "provenance":
        first["properties"]["status"] = "verified"
    else:
        first["properties"]["drainage_node_id"] = "unknown"
    paths["connections"] = tmp_path/"candidates.geojson"
    paths["connections"].write_text(json.dumps(collection))
    with rasterio.open(paths["dem"]) as dem, pytest.raises(ValueError):
        p6.validate_and_load_connections(load_json(p6.CONFIG_PATH), dem.read_masks(1) > 0, dem,
                                         paths, "provisional-benchmark")


def test_failed_parent_creates_diagnostic_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(p6, "ROOT", tmp_path)
    p3_id, p5_id = str(uuid4()), str(uuid4())
    with pytest.raises(FileNotFoundError):
        p6.run_coupling(p3_id, p5_id)
    manifest = load_json(next((tmp_path/"data/runs").glob("*/manifest.json")))
    assert manifest["status"] == "failed" and manifest["configuration"]["p3_run"] == p3_id


def test_changed_artifact_rejected(tmp_path):
    product = tmp_path/"data.csv"
    product.write_text("changed")
    manifest = {"stage": "P3", "outputs": [{"path": product.name, "sha256": "0"*64}]}
    with pytest.raises(ValueError, match="changed"):
        attested(tmp_path, manifest, product, "outputs")


def test_capacity_head_gate_and_shared_storage():
    mapping = {"hydraulic_parameters": {"conduit_shape": "CIRCULAR", "conduit_diameter_m": 2},
               "link_mapping": {"mapped": [{"swmm_id": "L", "swmm_from_node": "a", "swmm_to_node": "b",
                                            "length_m": 10}]},
               "node_mapping": {"mapped": [{"swmm_id": k, "ground_elevation_m": 10} for k in "ab"]}}
    groups = {"a": [{"connection_id": "x"}, {"connection_id": "y"}], "b": []}
    cap = p6.node_capacity(mapping, {"a": SimpleNamespace(head=9), "b": SimpleNamespace(head=10)},
                           {"L": SimpleNamespace(volume=4)}, groups, {"x": 1, "y": 2})
    assert cap["a"] == pytest.approx((10*np.pi-4)/2-3) and cap["b"] == 0


def test_historical_clock_rejects_gaps():
    row = {"index": 0, "relative_start_seconds": 0, "relative_end_seconds": 300}
    summary = {"rainfall": {"mode": "historical_observation_derived"}, "steps": 1, "time_series": [row]}
    start, historical = interval_clock(summary, 300)
    assert historical and start.year == 2000
    row["relative_start_seconds"] = 1
    with pytest.raises(ValueError, match="intervals"):
        interval_clock(summary, 300)


@pytest.mark.parametrize("fault", ["mask", "units", "time", "volume", "negative"])
def test_excess_contract_rejects_invalid_fields(fault):
    values = np.array([[0.1, -9999.]])
    mask = np.array([[True, False]])
    row = dict(timestamp="t0", rainfall_input_m3=90., coefficient_loss_m3=0.,
               infiltration_loss_m3=0., surface_water_input_m3=90.)
    ds = SimpleNamespace(units=["mm" if fault == "units" else "m"],
                         descriptions=["other" if fault == "time" else "t0"],
                         read_masks=lambda band: ~mask if fault == "mask" else mask,
                         read=lambda band: -values if fault == "negative" else values)
    if fault == "volume":
        row["surface_water_input_m3"] = 91.
    with pytest.raises(ValueError):
        interval_excess(ds, 0, row, mask, 900.)

@pytest.mark.parametrize("profile,expected,absent", [
    ("iterations", "MAX_TRIALS 50", "HEAD_TOLERANCE"),
    ("head", "HEAD_TOLERANCE 0.0001", "MAX_TRIALS"),
])
def test_solver_options_are_independent(upstream_runs, tmp_path, profile, expected, absent):
    from datetime import datetime, timedelta
    surface, drainage = upstream_runs
    paths = resolve(p6.ROOT, surface["run_id"], drainage)
    config = load_json(p6.CONFIG_PATH)["drainage_model"]
    target = tmp_path/"comparison.inp"
    start = datetime(2000, 1, 1)
    p6.create_zero_rainfall_model(paths["model"], target, start, start + timedelta(hours=1),
                                  30, config["solver_profiles"][profile])
    options = target.read_text().split("[OPTIONS]")[1].split("[")[0]
    assert expected in options and absent not in options
