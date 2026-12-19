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
from component_continuity import ComponentContinuity
from check_terminal_geometry import endpoint_depth, pool_volume, segment_area
from replay_terminal_storage import run as replay_terminal, terminal_model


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
    qualification = summary["hydraulic_qualification"]
    assert qualification["use"] == "diagnostic_only" and not qualification["field_validated"]
    assert qualification["local_continuity_exceedances"]
    diagnostics = summary["numerical_diagnostics"]
    ends = diagnostics["nonconverging_step_ends_ms"]
    assert ends == sorted(set(ends)) and len(ends) == diagnostics["nonconverging_steps"] > 0
    assert 100*len(ends)/diagnostics["hydraulic_steps"] == pytest.approx(
        diagnostics["nonconverging_steps_percent"], abs=0.005)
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
    # This component floods in the synthetic storm. Its signed balance depends
    # on integrating the flooding rate at every adaptive hydraulic step.
    original = next(c for c in components if c["component_id"] == "component_001")
    assert original["flooded_m3"] > 0
    replay = replay_terminal(p6.ROOT, summary["run_id"], ["drn_l_00029"], 1)
    final = replay["final_component_states"]["component_001"]
    assert final["cumulative_residual_m3"] == pytest.approx(original["residual_m3"], abs=1e-6)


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


def test_opposing_component_errors_and_transient_exceedances_remain_visible():
    components = [dict(component_id=k, node_ids=[k]) for k in ("a", "b", "outfall")]
    zero = dict.fromkeys(("a", "b", "outfall"), 0.)
    trace = ComponentContinuity(components, zero, "outfall", 0.001, 1)
    trace.record("first", dict(a=10., b=10., outfall=3.), zero,
                 dict(a=12., b=8., outfall=1.), 2.)
    trace.record("second", dict(a=0., b=2., outfall=0.), dict(a=2., b=0., outfall=0.),
                 dict(a=8., b=12., outfall=0.), 3.)
    assert [r["residual_m3"] for r in trace.rows] == [-2., 2., 0., 2., -2., 0.]
    assert [r["outfall_m3"] for r in trace.rows] == [0., 0., 2., 0., 0., 1.]
    assert all(r["cumulative_residual_m3"] == 0 for r in trace.rows[3:])
    assert trace.unresolved == {"a", "b"}
    assert trace.reconciles([dict(component_id=k, residual_m3=0.) for k in zero])


def test_single_interval_error_after_large_admission_is_retained():
    trace = ComponentContinuity([dict(component_id="x", node_ids=["out"])], {"x":0.}, "out", 0.001, 1)
    trace.record("first", {"out":1000.}, {"out":0.}, {"x":0.}, 1000.)
    trace.record("second", {"out":2.}, {"out":0.}, {"x":2.1}, 1000.)
    assert not trace.unresolved
    assert trace.interval_exceedances == {"x"}
    assert trace.rows[-1]["residual_m3"] == pytest.approx(-0.1)


@pytest.mark.parametrize("depth", [0., 0.458, 0.865, 1.])
def test_partial_circular_pool_and_endpoint_head(depth):
    # Independent disk strips: area of each horizontal strip times its wet length.
    diameter, drop, length = 1., 3., 119.817903
    points, weights = np.polynomial.legendre.leggauss(24)
    angle = (points+1)*np.pi/4
    height = depth*np.sin(angle)**2
    widths = 2*np.sqrt(height*(diameter-height))
    wet_lengths = length*(depth-height)/drop
    volume = np.dot(weights, widths*wet_lengths*depth*np.sin(2*angle))*np.pi/4
    assert pool_volume(depth, diameter, length, drop) == pytest.approx(volume, abs=1e-8)
    native_volume = length*segment_area(depth, diameter)/2
    assert endpoint_depth(native_volume, diameter, length) == pytest.approx(depth, abs=1e-8)


def test_dry_terminal_storage_against_native_inflow(upstream_runs, tmp_path):
    """Drive the existing dry circular reach at its closed low end, independently of P6."""
    import math
    from datetime import datetime, timedelta
    from pyswmm import Simulation, Nodes, Links

    surface, drainage = upstream_runs
    paths = resolve(p6.ROOT, surface["run_id"], drainage)
    model = tmp_path/"terminal.inp"
    start = datetime(2000, 1, 1)
    p6.create_zero_rainfall_model(paths["model"], model, start, start + timedelta(hours=1), 30, {})
    mapping = load_json(paths["mapping"])["link_mapping"]["mapped"]
    length = next(r["length_m"] for r in mapping if r["swmm_id"] == "drn_l_00029")
    with Simulation(str(model)) as simulation:
        simulation.start()
        link = Links(simulation)["drn_l_00029"]
        wet = Nodes(simulation)["drn_n_00008"]
        dry = Nodes(simulation)["drn_n_00010"]
        initial = link.volume
        wet.generated_inflow(0.005)
        for _ in simulation:
            pass
        y = wet.depth
        assert dry.depth == pytest.approx(0) and 0 < y < 1
        assert wet.volume == wet.statistics["flooding_volume"] == 0
        # Circular segment area at the wet end of the modeled 1 m diameter reach.
        area = math.acos(1-2*y)/4 - (0.5-y)*math.sqrt(y*(1-y))
        assert link.volume == pytest.approx(length*area/2, rel=0.001)
        admitted = wet.statistics["lateral_infow_vol"]
        assert admitted > 0 and initial + admitted - link.volume < -0.01*admitted


def test_terminal_subreaches_preserve_section_profile_and_length(upstream_runs):
    surface, drainage = upstream_runs
    model = resolve(p6.ROOT, surface["run_id"], drainage)["model"].read_text(encoding="utf-8")
    link = "drn_l_00004"
    assert terminal_model(model, [link], 1)[0] == model
    refined, links, vertices = terminal_model(model, [link], 4)

    def rows(text, section):
        lines = text.partition(f"[{section}]")[2].partition("[")[0].splitlines()
        return {r[0]:r for line in lines if (r := line.partition(";")[0].split())}

    length = float(rows(model, "CONDUITS")[link][3])
    reaches = [rows(refined, "CONDUITS")[k] for k in links[link]]
    assert sum(float(r[3]) for r in reaches) == pytest.approx(length)
    chain = ["drn_n_00055", *vertices[link], "drn_n_00056"]
    assert [(r[1], r[2]) for r in reaches] == list(zip(chain, chain[1:]))
    assert all(rows(refined, "XSECTIONS")[k][1:] == rows(model, "XSECTIONS")[link][1:] for k in links[link])
    elevations = [float(rows(refined, "JUNCTIONS")[n][1]) for n in chain]
    np.testing.assert_allclose(elevations, np.linspace(elevations[0], elevations[-1], len(chain)))
    assert all(float(rows(refined, "JUNCTIONS")[n][5]) == 0 for n in vertices[link])
