"""Run the reproducible P6 P3-surface to P5-SWMM coupling prototype.

The original P3 and P5 products are preserved. A derived SWMM input disables
its rainfall time series, while P3 surface excess is injected as generated
inflow at existing P4/P5 nodes. SWMM flooding is returned only to existing P4
surface connection candidates; other flooding is recorded as unmapped.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.transform import rowcol
from rasterio.warp import transform as project_points

from component_continuity import ComponentContinuity
from coupling_inputs import interval_clock, interval_excess, load_json, resolve
from surface_routing_core import MassBalanceError, RoutingParameters, route_step
from run_manifest import file_record, record_period, simulation_run, validation_results
from water_budget import budget, exchange_budget, exchange_steps, funded_rate, settle_inlet, surface_budgets


ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "coupling_model.json"
ROUTING_CONFIG_PATH = ROOT / "config" / "surface_routing.json"
PRODUCTION_PATH = ROOT / "config" / "coupling_production.json"
SCRIPT_VERSION = "p6-coupling-2.2"
MAPPING_MODES = ("verified-only", "provisional-benchmark")


def measured(value: object) -> float:
    """A missing hydraulic flux or storage invalidates its integrated budget."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite hydraulic measurement in volume accounting")
    return number


def timestamp_value(value: object) -> str:
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def validate_and_load_connections(config: dict, valid: np.ndarray, template: rasterio.DatasetReader, paths, mode) -> list[dict]:
    payload = load_json(paths["connections"])
    if payload.get("crs", {}).get("properties", {}).get("name") != "EPSG:4326":
        raise ValueError("P4 connection candidates must use EPSG:4326")
    nodes = {f["properties"]["node_id"]: f for f in load_json(paths["nodes"])["features"]}
    terrain = {f["properties"]["metadata"]["surface_cell_id"]: f for f in nodes.values()
               if f["properties"]["source"] == "terrain_inferred"}
    mapping = load_json(paths["mapping"])
    swmm_nodes = {item["p4_id"]: item for item in mapping["node_mapping"]["mapped"]}
    if mode not in MAPPING_MODES or str(template.crs) != config["surface_grid"]["crs"]:
        raise ValueError("Unsupported mapping mode or terrain CRS")
    occupied = set()
    candidates = []
    seen_ids: set[str] = set()
    seen_cells: set[str] = set()
    for feature in payload.get("features", []):
        properties = feature["properties"]
        connection_id = str(feature.get("id") or properties.get("connection_id") or "")
        surface_cell_id = str(properties.get("surface_cell_id") or "")
        p4_node_id = str(properties.get("drainage_node_id") or "")
        if not connection_id or connection_id in seen_ids or feature.get("id") != properties.get("connection_id", feature.get("id")):
            raise ValueError(f"Invalid or duplicate P4 connection ID: {connection_id}")
        if not surface_cell_id or surface_cell_id in seen_cells:
            raise ValueError(f"Invalid or duplicate P4 surface cell ID: {surface_cell_id}")
        if p4_node_id not in nodes or p4_node_id not in swmm_nodes:
            raise ValueError(f"P4 connection {connection_id} does not map to a valid P4/P5 node: {p4_node_id}")
        provenance = properties["source"], properties["method"], properties["status"]
        if provenance != ("terrain_inferred", "nearest_observed_drainage_node", "candidate_only_no_transfer_simulated"):
            raise ValueError(f"Unsupported mapping provenance for {connection_id}")
        lon = measured(properties["surface_longitude"])
        lat = measured(properties["surface_latitude"])
        xs, ys = project_points("EPSG:4326", config["surface_grid"]["crs"], [lon], [lat])
        row, col = rowcol(template.transform, xs[0], ys[0])
        row, col = int(row), int(col)
        if row < 0 or col < 0 or row >= valid.shape[0] or col >= valid.shape[1] or not bool(valid[row, col]):
            raise ValueError(f"P4 connection {connection_id} maps outside the valid P3 working grid")
        geometry = feature["geometry"]
        origin = terrain.get(surface_cell_id)
        destination = nodes[p4_node_id]
        endpoints = [[lon, lat], destination["geometry"]["coordinates"]]
        if (origin is None or origin["geometry"]["coordinates"] != endpoints[0] or
                destination["properties"]["source"] not in ("government_dataset", "observed_osm") or
                geometry["type"] != "LineString" or geometry["coordinates"] != endpoints):
            raise ValueError(f"Candidate {connection_id} has inconsistent P4 endpoints")
        xs, ys = project_points("EPSG:4326", template.crs, *zip(*endpoints))
        distance = measured(properties["distance_m"])
        if abs(math.hypot(xs[1]-xs[0], ys[1]-ys[0]) - distance) > 0.1 or (row, col) in occupied:
            raise ValueError(f"Invalid distance or duplicate projected source cell for {connection_id}")
        occupied.add((row, col))
        receiver = swmm_nodes[p4_node_id]
        active = (mode == "provisional-benchmark" and receiver["feature_type"] == "junction"
                  and properties["confidence"] in {"low", "medium", "high"})
        candidate = {
            "connection_id": connection_id,
            "surface_cell_id": surface_cell_id,
            "surface_row": row,
            "surface_col": col,
            "surface_latitude": lat,
            "surface_longitude": lon,
            "p4_node_id": p4_node_id,
            "swmm_node_id": receiver["swmm_id"],
            "terrain_node_id": origin["properties"]["node_id"],
            "verified": False, "active": active, "mapping_mode": mode,
            "receiver_type": receiver["feature_type"],
            "distance_m": distance,
            "confidence": properties.get("confidence"),
            "source": properties.get("source"),
            "method": properties.get("method"),
            "status": properties.get("status"),
            "geometry": feature.get("geometry"),
        }
        seen_ids.add(connection_id)
        seen_cells.add(surface_cell_id)
        candidates.append(candidate)
    return sorted(candidates, key=lambda item: item["connection_id"])


def create_zero_rainfall_model(source_path, target, start, end, observation_seconds, controls) -> None:
    source = source_path.read_text(encoding="utf-8")
    source = source.replace("ALLOW_PONDING YES", "ALLOW_PONDING NO")
    # With no control rules this only lands native steps on the existing observation
    # boundaries, as swmm_stride did, while exposing each adaptive step to Python.
    if re.search(r"(?im)^\s*(RULE_STEP\s|\[CONTROLS\])", source):
        raise ValueError("P6 requires a control-free prototype INP for exchange grid alignment")
    source = re.sub(r"(?im)^(ROUTING_STEP\s+(\S+))[ \t]*$", r"\1\nRULE_STEP \2", source)
    for prefix, time in (("START", start), ("REPORT_START", start), ("END", end)):
        for suffix, value in (("DATE", time.strftime("%m/%d/%Y")), ("TIME", time.strftime("%H:%M:%S"))):
            source, count = re.subn(rf"(?m)^{prefix}_{suffix} .+$", f"{prefix}_{suffix} {value}", source)
            if count != 1:
                raise ValueError(f"Missing or duplicate INP option {prefix}_{suffix}")
    if controls:
        options = ["[OPTIONS]"]
        if "maximum_trials" in controls:
            trials = controls["maximum_trials"]
            if type(trials) is not int or trials <= 0:
                raise ValueError("Invalid maximum trials")
            options.append(f"MAX_TRIALS {trials}")
        if "head_tolerance_m" in controls:
            tolerance = measured(controls["head_tolerance_m"])
            if tolerance <= 0:
                raise ValueError("Invalid head tolerance")
            options.append(f"HEAD_TOLERANCE {tolerance}")
        for entry in options[1:]:
            if re.search(rf"(?im)^\s*{entry.split()[0]}\s", source):
                raise ValueError("P5 already specifies the selected numerical option")
        source = source.replace("[OPTIONS]", "\n".join(options))
    observation = str(timedelta(seconds=observation_seconds))
    source, count = re.subn(r"(?m)^REPORT_STEP .+$", f"REPORT_STEP {observation}", source)
    if count != 1:
        raise ValueError("Missing or duplicate P5 report step")
    section = ""
    rain_rows = gages = 0
    lines = []
    for line in source.splitlines():
        stripped = line.partition(";")[0].strip()
        if stripped.startswith("["):
            section = stripped.upper()
        elif stripped:
            parts = stripped.split()
            if section == "[RAINGAGES]":
                if parts[-2:] != ["TIMESERIES", "SyntheticStorm"]:
                    raise ValueError("Unsupported rainfall gage in P5 input")
                gages += 1
            elif section == "[TIMESERIES]":
                if len(parts) != 4 or parts[0] != "SyntheticStorm":
                    raise ValueError("Unsupported P5 forcing series")
                parts[-1] = "0"
                line = " ".join(parts)
                rain_rows += 1
            elif section in {"[INFLOWS]", "[DWF]", "[RDII]", "[GROUNDWATER]", "[FILES]"}:
                raise ValueError("P6 requires exclusive ownership of external inflows")
        lines.append(line)
    if "ALLOW_PONDING NO" not in lines or not rain_rows or not gages:
        raise ValueError("Could not isolate surface forcing in derived P5 model")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def node_capacity(mapping, nodes, links, groups, reserves):
    """Allocate each conduit endpoint half of its current unoccupied benchmark volume."""
    hydraulic = mapping["hydraulic_parameters"]
    diameter = measured(hydraulic["conduit_diameter_m"])
    if hydraulic["conduit_shape"] != "CIRCULAR" or diameter <= 0:
        raise ValueError("Unsupported conduit capacity model")
    area = math.pi * (diameter / 2)**2
    capacity = dict.fromkeys(groups, 0.0)
    for item in mapping["link_mapping"]["mapped"]:
        length = measured(item["length_m"])
        occupied = measured(links[item["swmm_id"]].volume)
        if length <= 0 or occupied < 0:
            raise ValueError("Invalid conduit storage")
        free = max(0.0, area * length - occupied) / 2
        for node in (item["swmm_from_node"], item["swmm_to_node"]):
            if node in groups:
                capacity[node] += free
    for item in mapping["node_mapping"]["mapped"]:
        node = item["swmm_id"]
        if node in groups:
            available = capacity[node] - sum(reserves[c["connection_id"]] for c in groups[node])
            below_ground = measured(nodes[node].head) < measured(item["ground_elevation_m"])
            capacity[node] = max(0.0, available) if below_ground else 0.0
    return capacity


class SurfaceCoupler:
    """Reuse the P3 raster routing step while adding explicit coupling sinks/sources."""

    def __init__(self, dem: np.ndarray, valid: np.ndarray, direction: np.ndarray, template: rasterio.DatasetReader, candidates: list[dict], config: dict, routing_config: dict) -> None:
        self.dem = dem
        self.valid = valid
        self.direction = direction
        self.template = template
        self.candidates = candidates
        self.config = config
        self.cell_area_m2 = float(template.transform.a * abs(template.transform.e))
        params_payload = {key: routing_config[key] for key in RoutingParameters.__dataclass_fields__}
        self.params = RoutingParameters(**params_payload)
        self.params.validate()
        self.exchange_seconds = float(config["transfer"]["exchange_interval_seconds"])
        if abs(self.exchange_seconds - self.params.timestep_seconds) > 1e-9:
            raise ValueError("P6 exchange interval must match the P3 routing timestep")
        self.max_rate_cms = float(config["transfer"]["maximum_transfer_rate_cms_per_connection"])
        if not math.isfinite(self.max_rate_cms) or self.max_rate_cms <= 0:
            raise ValueError("P6 transfer rate must be positive")
        self.depth = np.zeros(dem.shape, dtype=np.float64)
        self.depth[~valid] = 0.0
        self.initial_storage_m3 = 0.0
        self.total_rainfall_m3 = 0.0
        self.total_coefficient_loss_m3 = 0.0
        self.total_infiltration_loss_m3 = 0.0
        self.total_boundary_outflow_m3 = 0.0
        self.total_transfer_m3 = 0.0
        self.total_overflow_return_m3 = 0.0
        self.states: list[dict] = []
        self.transfer_rows: list[dict] = []
        self.maximum_depth_m = 0.0
        self.maximum_depth_timestamp = None

    def _add_overflow(self, timestamp: str, overflow_by_cell: dict[str, float]) -> float:
        added = 0.0
        for candidate in self.candidates:
            volume = measured(overflow_by_cell.get(candidate["connection_id"], 0.0))
            if volume < 0:
                raise ValueError("Negative SWMM overflow return")
            if volume <= 0:
                continue
            row, col = candidate["surface_row"], candidate["surface_col"]
            self.depth[row, col] += volume / self.cell_area_m2
            added += volume
        self.total_overflow_return_m3 += added
        return added

    def step(self, timestamp: str, record, surface_input, capacity, overflow_by_cell: dict[str, float] | None = None) -> dict:
        overflow_by_cell = overflow_by_cell or {}
        overflow_return = self._add_overflow(timestamp, overflow_by_cell)
        rainfall_volume = record["rainfall_input_m3"]
        coefficient_loss_volume = record["coefficient_loss_m3"]
        infiltration_volume = record["infiltration_loss_m3"]
        self.depth += surface_input
        pre_route_volume = float(np.sum(self.depth[self.valid] * self.cell_area_m2))
        self.depth, boundary_outflow = route_step(self.dem, self.depth, self.valid, self.direction, self.cell_area_m2, self.params, self.template.transform.a, abs(self.template.transform.e))
        stored_before_transfer = float(np.sum(self.depth[self.valid] * self.cell_area_m2))
        if abs(pre_route_volume - boundary_outflow - stored_before_transfer) > self.params.mass_balance_tolerance_m3:
            raise MassBalanceError("P6 surface routing residual exceeded the P3 tolerance")
        transfer_total = 0.0
        for candidate in self.candidates:
            row, col = candidate["surface_row"], candidate["surface_col"]
            available = max(0.0, float(self.depth[row, col] * self.cell_area_m2))
            limit = self.max_rate_cms * self.exchange_seconds
            node = candidate["swmm_node_id"]
            node_limit = capacity[node]
            transfer = min(available, limit, node_limit)
            capacity[node] -= transfer
            pre_transfer = available
            if transfer > 0:
                self.depth[row, col] = (available - transfer) / self.cell_area_m2
            post_transfer = max(0.0, float(self.depth[row, col] * self.cell_area_m2))
            transfer_total += transfer
            self.transfer_rows.append({
                "timestamp": timestamp,
                "connection_id": candidate["connection_id"],
                "surface_cell_id": candidate["surface_cell_id"],
                "p4_node_id": candidate["p4_node_id"],
                "swmm_node_id": candidate["swmm_node_id"],
                "transfer_volume_m3": transfer,
                "pre_transfer_surface_water_m3": pre_transfer,
                "post_transfer_surface_water_m3": post_transfer,
                "configured_transfer_limit_m3": limit,
                "remaining_node_capacity_before_m3": node_limit,
                "configured_transfer_rate_cms": self.max_rate_cms,
                "source": candidate["source"],
                "method": candidate["method"],
            })
        self.total_rainfall_m3 += rainfall_volume
        self.total_coefficient_loss_m3 += coefficient_loss_volume
        self.total_infiltration_loss_m3 += infiltration_volume
        self.total_boundary_outflow_m3 += boundary_outflow
        self.total_transfer_m3 += transfer_total
        stored = float(np.sum(self.depth[self.valid] * self.cell_area_m2))
        if stored < -1e-9:
            raise MassBalanceError("P6 surface water became negative")
        cumulative_surface_residual = self.initial_storage_m3 + self.total_rainfall_m3 - self.total_coefficient_loss_m3 - self.total_infiltration_loss_m3 - self.total_boundary_outflow_m3 - self.total_transfer_m3 + self.total_overflow_return_m3 - stored
        step = {
            "index": len(self.states),
            "timestamp": timestamp,
            "rainfall_input_m3": rainfall_volume,
            "coefficient_loss_m3": coefficient_loss_volume,
            "infiltration_loss_m3": infiltration_volume,
            "surface_water_input_m3": float(np.sum(surface_input * self.cell_area_m2)),
            "boundary_outflow_m3": boundary_outflow,
            "overflow_return_m3": overflow_return,
            "surface_to_drainage_m3": transfer_total,
            "stored_surface_water_m3": stored,
            "surface_mass_balance_residual_m3": cumulative_surface_residual,
            "water_depth_m": self.depth.copy(),
        }
        step_max_depth = float(np.max(self.depth[self.valid])) if np.any(self.valid) else 0.0
        if step_max_depth > self.maximum_depth_m:
            self.maximum_depth_m = step_max_depth
            self.maximum_depth_timestamp = timestamp
        self.states.append(step)
        return step

    def final_state(self, timestamp: str, overflow_by_cell: dict[str, float], unused: dict[str, float]) -> dict:
        refund = sum(unused.values())
        for candidate in self.candidates:
            self.depth[candidate["surface_row"], candidate["surface_col"]] += unused[candidate["connection_id"]] / self.cell_area_m2
        overflow_return = self._add_overflow(timestamp, overflow_by_cell)
        stored = float(np.sum(self.depth[self.valid] * self.cell_area_m2))
        residual = self.initial_storage_m3 + self.total_rainfall_m3 - self.total_coefficient_loss_m3 - self.total_infiltration_loss_m3 - self.total_boundary_outflow_m3 - self.total_transfer_m3 + refund + self.total_overflow_return_m3 - stored
        state = {
            "index": len(self.states),
            "timestamp": timestamp,
            "rainfall_input_m3": 0.0,
            "coefficient_loss_m3": 0.0,
            "infiltration_loss_m3": 0.0,
            "surface_water_input_m3": 0.0,
            "boundary_outflow_m3": 0.0,
            "overflow_return_m3": overflow_return,
            "surface_to_drainage_m3": 0.0,
            "stored_surface_water_m3": stored,
            "surface_mass_balance_residual_m3": residual,
            "water_depth_m": self.depth.copy(),
            "poststorm_state": True,
            "unused_capture_return_m3": refund,
            "unused_capture_by_connection_m3": dict(unused),
            "inlet_carry_m3": 0.0,
        }
        if float(np.max(self.depth[self.valid])) > self.maximum_depth_m:
            self.maximum_depth_m = float(np.max(self.depth[self.valid]))
            self.maximum_depth_timestamp = timestamp
        self.states.append(state)
        return state


def candidate_by_node(candidates: list[dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = defaultdict(list)
    for candidate in candidates:
        result[candidate["swmm_node_id"]].append(candidate)
    return dict(result)


def set_generated_inflows(nodes, candidate_rates: dict[str, float], candidate_nodes: list[str]) -> None:
    for node_id in candidate_nodes:
        nodes[node_id].generated_inflow(float(candidate_rates.get(node_id, 0.0)))



def run_coupling(p3_run, p5_run=None, mode=None, solver_profile=None) -> dict:
    run_id = str(uuid4())
    folder = ROOT / "data/runs" / run_id / "coupling"
    with simulation_run(ROOT, "P6", [], [folder], [CONFIG_PATH, ROUTING_CONFIG_PATH, PRODUCTION_PATH], run_id=run_id) as manifest:
        production = manifest["configuration"]["coupling_production"]
        default_mode = manifest["configuration"]["coupling_model"]["default_mapping_mode"]
        if production["mapping_mode"] != "verified-only" or default_mode != "verified-only":
            raise ValueError("Provisional transfers require explicit selection")
        if p5_run is None:
            p5_run = production["p5_run"]
        if solver_profile is None:
            solver_profile = production["solver_profile"]
        if mode is None:
            mode = production["mapping_mode"]
        manifest["configuration"].update(p3_run=p3_run, p5_run=p5_run, mapping_mode=mode, solver_profile=solver_profile)
        paths = resolve(ROOT, p3_run, p5_run)
        manifest["inputs"].extend(file_record(ROOT, path) for path in paths.values())
        manifest["configuration"]["p4_run"] = paths["nodes"].parents[1].name
        result = _run_coupling(run_id, folder, paths, mode, solver_profile, production)
        summary = result["summary"]
        record_period(manifest, [summary["simulation_start"], summary["simulation_end"]], 0)
        manifest["configuration"]["clock"] = summary["clock"]
        if summary["rainfall"]["historical"]:
            manifest["engine_start"], manifest["engine_end"] = manifest["simulation_start"], manifest["simulation_end"]
            manifest["simulation_start"] = manifest["simulation_end"] = None
        manifest["hydraulic_qualification"] = summary["hydraulic_qualification"]
        checks = result["validation"]
        validation_results(manifest, {k: v for k, v in checks.items() if isinstance(v, bool)})
        manifest["raw_global_closure"] = checks["strict_global_volume_diagnostic"]
        return result


def _run_coupling(run_id, folder, paths, mode, solver_profile, production) -> dict:
    from pyswmm import Links, Nodes, Output, Simulation, SystemStats
    from swmm.toolkit.shared_enum import LinkAttribute
    from swmm.toolkit import solver
    from run_swmm import parse_report_balance, routing_diagnostics

    config = load_json(CONFIG_PATH)
    routing_config = load_json(ROUTING_CONFIG_PATH)
    results = folder / "results"
    depth_dir = results / "coupled_surface_depth"
    preview = folder / "preview"
    model = folder / "input/bellandur_coupled_zero_rain.inp"
    report = results / "bellandur_coupled.rpt"
    binary = results / "bellandur_coupled.out"
    transfer_path = results / "surface_to_swmm_timeseries.csv"
    overflow_path = results / "swmm_to_surface_timeseries.csv"
    balance_path = results / "coupling_water_balance.json"
    validation_path = results / "p6_validation.json"
    summary_path = results / "coupling_summary.json"
    connection_path = folder / "metadata/coupling_connections.json"
    p3_summary = load_json(paths["summary"])
    p3_validation = load_json(paths["validation"])
    assessment = load_json(paths["assessment"])
    mapping = load_json(paths["mapping"])
    report_step = float(routing_config["timestep_seconds"])
    hydraulic_step = float(config["drainage_model"]["observation_interval_seconds"])
    native_step = load_json(paths["p5_manifest"])["configuration"]["effective_routing_step_seconds"]
    if paths["model"].parents[1].name == production["p5_run"] and native_step != production["routing_step_seconds"]:
        raise ValueError("Pinned P5 routing step differs from the production configuration")
    if native_step <= 0 or hydraulic_step % native_step or report_step % hydraulic_step:
        raise ValueError("P5 routing, observation and coupling steps must align")
    simulation_start, historical = interval_clock(p3_summary, report_step)
    initial_timestamp = timestamp_value(simulation_start)
    rainfall_records = p3_summary["time_series"]
    simulation_end = simulation_start + timedelta(seconds=report_step * len(rainfall_records))
    with rasterio.open(paths["dem"]) as template, rasterio.open(paths["excess"]) as excess:
        if (excess.count != len(rainfall_records) or excess.tags().get("RUN_ID") != p3_summary["run_id"] or
                (excess.shape, excess.transform, excess.crs) != (template.shape, template.transform, template.crs)):
            raise ValueError("P3 excess raster run, dimensions or band count mismatch")
        dem = template.read(1).astype(np.float64)
        nodata = template.nodata
        valid = template.read_masks(1) != 0
        if not np.array_equal(valid, np.isfinite(dem) & (dem != nodata)):
            raise ValueError("Inconsistent P3 terrain mask")
        with rasterio.open(paths["direction"]) as direction_dataset:
            if (direction_dataset.shape, direction_dataset.crs, direction_dataset.transform) != (
                    template.shape, template.crs, template.transform):
                raise ValueError("P3 DEM and flow-direction grids are not aligned")
            if not np.array_equal(valid, direction_dataset.read_masks(1) != 0):
                raise ValueError("P3 direction and DEM masks disagree")
            direction = direction_dataset.read(1)
        all_candidates = validate_and_load_connections(config, valid, template, paths, mode)
        candidates = [c for c in all_candidates if c["active"]]
        surface = SurfaceCoupler(dem, valid, direction, template, candidates, config, routing_config)
        candidate_nodes = sorted({candidate["swmm_node_id"] for candidate in candidates})
        candidates_for_node = candidate_by_node(candidates)
        create_zero_rainfall_model(paths["model"], model, simulation_start, simulation_end, hydraulic_step,
                                   config["drainage_model"]["solver_profiles"][solver_profile])
        results.mkdir(parents=True, exist_ok=True)
        overflow_rows: list[dict] = []
        node_rows: list[dict] = []
        link_rows: list[dict] = []
        node_ids = sorted(assessment["simulated_node_ids"])
        link_ids = sorted(assessment["simulated_link_ids"])
        boundaries = {node: component["boundary_source"] for component in assessment["components"]
                      for node in component["node_ids"]}
        reserves = {c["connection_id"]: 0.0 for c in candidates}
        rates = dict.fromkeys(candidate_nodes, 0.0)
        exchange_trace = []
        step_lengths = []
        with Simulation(str(model), str(report), str(binary)) as sim:
            sim.start()
            if timestamp_value(sim.start_time) != initial_timestamp:
                raise ValueError("SWMM and surface clocks start at different instants")
            duration_ms = round((sim.end_time - sim.start_time).total_seconds() * 1000)
            sample_ms, exchange_ms = round(hydraulic_step * 1000), round(report_step * 1000)
            if duration_ms != len(rainfall_records) * exchange_ms or exchange_ms % sample_ms:
                raise ValueError("Hydraulic observations, forcing and exchange clocks disagree")
            nodes = {n: Nodes(sim)[n] for n in node_ids}
            # A failed routing step can increment several native node counters.
            # Count each such step once, before advancing to the next step.
            node_indices = range(len(Nodes(sim)))
            previous_failures = sum(solver.node_get_stats(i).nonConvergedCount for i in node_indices)
            failed_step_ends_ms = []
            links = {k: Links(sim)[k] for k in link_ids}
            stats = SystemStats(sim)
            initial_drain_storage = sum(n.volume for n in nodes.values()) + sum(k.volume for k in links.values())
            components = [c for c in assessment["components"] if c["status"] == "simulated"]

            def component_storage():
                return {c["component_id"]: sum(measured(nodes[n].volume) for n in c["node_ids"])
                        + sum(measured(links[k].volume) for k in c["link_ids"]) for c in components}

            initial_by_component = component_storage()
            limits = config["validation"]
            component_trace = ComponentContinuity(components, initial_by_component, assessment["outfall_candidate"],
                limits["mass_balance_tolerance_m3"], limits["solver_continuity_limit_percent"])
            previous_flood = {n: measured(node.flooding) for n, node in nodes.items()}
            previous_admission = {n: measured(node.statistics["lateral_infow_vol"]) for n, node in nodes.items()}
            sample_flood = dict.fromkeys(node_ids, 0.0)
            interval_flood = dict.fromkeys(node_ids, 0.0)
            interval_admission = dict.fromkeys(node_ids, 0.0)

            def advance_surface(index, timestamp, returned):
                record = rainfall_records[index]
                field = interval_excess(excess, index, record, valid, surface.cell_area_m2)
                capacity = node_capacity(mapping, nodes, links, candidates_for_node, reserves)
                state = surface.step(timestamp, record, field, capacity, returned)
                state["inlet_carry_m3"] = sum(reserves.values())

            def schedule():
                offered = defaultdict(float)
                for row in surface.transfer_rows[-len(candidates):]:
                    reserves[row["connection_id"]] += row["transfer_volume_m3"]
                    offered[row["swmm_node_id"]] += row["transfer_volume_m3"]
                for node, group in candidates_for_node.items():
                    funded = sum(reserves[c["connection_id"]] for c in group)
                    rates[node] = funded_rate(offered[node], funded, rates[node], report_step, native_step)
                set_generated_inflows(nodes, rates, candidate_nodes)

            advance_surface(0, initial_timestamp, {})
            schedule()
            elapsed_ms = 0
            while elapsed_ms < duration_ms:
                days = solver.swmm_step()
                next_ms = round(days * 86400000) if days else duration_ms
                if not elapsed_ms < next_ms <= min(duration_ms, (elapsed_ms // sample_ms + 1) * sample_ms):
                    raise ValueError("Native SWMM step skipped an observation boundary")
                dt = (next_ms - elapsed_ms) / 1000.0
                step_lengths.append(dt)
                elapsed_ms = next_ms
                failures = sum(solver.node_get_stats(i).nonConvergedCount for i in node_indices)
                if failures > previous_failures:
                    failed_step_ends_ms.append(elapsed_ms)
                previous_failures = failures
                for n, node in nodes.items():
                    flow = measured(node.flooding)
                    sample_flood[n] += (previous_flood[n] + flow) * 0.5 * dt
                    previous_flood[n] = flow
                if elapsed_ms % sample_ms:
                    continue
                current = timestamp_value(simulation_start + timedelta(milliseconds=elapsed_ms))
                for n, node in nodes.items():
                    cumulative = measured(node.statistics["lateral_infow_vol"])
                    admitted = cumulative - previous_admission[n]
                    previous_admission[n] = cumulative
                    interval_admission[n] += admitted
                    interval_flood[n] += sample_flood[n]
                    node_rows.append(dict(timestamp=current, node_id=n, interval_seconds=hydraulic_step,
                        depth_m=measured(node.depth), head_m=measured(node.head), total_inflow_cms=measured(node.total_inflow),
                        lateral_inflow_cms=measured(node.lateral_inflow), total_outflow_cms=measured(node.total_outflow),
                        flooding_cms=previous_flood[n], volume_m3=measured(node.volume),
                        flooding_volume_m3=sample_flood[n], lateral_inflow_volume_m3=admitted))
                    sample_flood[n] = 0.0
                for k, link in links.items():
                    flow = measured(link.flow)
                    link_rows.append(dict(timestamp=current, link_id=k, flow_cms=flow, depth_m=measured(link.depth),
                                          volume_m3=measured(link.volume)))
                if elapsed_ms % exchange_ms:
                    continue
                component_trace.record(current, interval_admission, interval_flood, component_storage(),
                                       measured(stats.routing_stats["outflow"]))
                returned = {}
                funded_balances = reserves.copy()
                for n in node_ids:
                    group = candidates_for_node.get(n, [])
                    ids = [c["connection_id"] for c in group]
                    settle_inlet(reserves, ids, interval_admission[n])
                    volume = interval_flood[n]
                    if volume > 0:
                        for c in group or [None]:
                            share = volume / len(group) if c else volume
                            if c:
                                returned[c["connection_id"]] = share
                            overflow_rows.append(dict(timestamp=current, swmm_node_id=n,
                                connection_id=c["connection_id"] if c else "", surface_cell_id=c["surface_cell_id"] if c else "",
                                flooding_rate_cms_average=share / report_step, overflow_volume_m3=share,
                                returned_to_surface_volume_m3=share if c else 0.0,
                                unmapped_overflow_volume_m3=0.0 if c else share, boundary_source=boundaries[n],
                                source="model_assumption"))
                for row in surface.transfer_rows[-len(candidates):]:
                    key = row["connection_id"]
                    row["native_admitted_m3"] = funded_balances[key] - reserves[key]
                    row["closing_reservation_m3"] = reserves[key]
                    row["final_refund_m3"] = reserves[key] if elapsed_ms == duration_ms else 0.0
                exchange_trace.append({"timestamp": current, "prescribed_rate_by_node_cms": dict(rates),
                                       "reserved_by_connection_m3": dict(reserves),
                                       "native_admission_by_node_m3": dict(interval_admission)})
                interval_admission = dict.fromkeys(node_ids, 0.0)
                interval_flood = dict.fromkeys(node_ids, 0.0)
                if elapsed_ms == duration_ms:
                    surface.final_state(current, returned, reserves)
                else:
                    advance_surface(elapsed_ms // exchange_ms, current, returned)
                    schedule()
            final_by_component = component_storage()
            native = stats.routing_stats
    with Output(str(binary)) as output:
        velocities = {k: output.link_series(k, LinkAttribute.FLOW_VELOCITY) for k in link_ids}
        for row in link_rows:
            stamp = parse_timestamp(row["timestamp"]).replace(tzinfo=None)
            row["velocity_mps"] = measured(velocities[row["link_id"]][stamp])
    report_balance = parse_report_balance(report)
    actual_generated_inflow_m3 = sum(row["lateral_inflow_volume_m3"] for row in node_rows)
    actual_flooding_m3 = sum(row["flooding_volume_m3"] for row in node_rows)
    unused_capture = sum(reserves.values())
    net_capture = surface.total_transfer_m3 - unused_capture
    outfall_id = assessment["outfall_candidate"]
    surface_total_depth = max(float(np.max(state["water_depth_m"][surface.valid])) for state in surface.states)
    max_node_row = max(node_rows, key=lambda row: row["depth_m"], default={})
    total_returned = surface.total_overflow_return_m3
    total_unmapped = sum(row["unmapped_overflow_volume_m3"] for row in overflow_rows)
    # SWMM integrates all external boundary discharge at its adaptive substeps.
    actual_external_outflow_m3 = measured(native["outflow"])
    hydraulic_losses = measured(native["evaporation_loss"]) + measured(native["seepage_loss"])
    other_inflows = sum(measured(native[key]) for key in ("dry_weather_inflow", "wet_weather_inflow",
                                                          "groundwater_inflow", "II_inflow"))
    # Toolkit 0.17 exposes routing flux totals in project units and storage in
    # internal ft³. Use SWMM's own SI UCF(VOLUME), also checked against object volumes.
    native_budget = budget(native["external_inflow"] + other_inflows,
                           native["outflow"] + native["flooding"] + hydraulic_losses,
                           native["initial_storage"] * 0.02832, native["final_storage"] * 0.02832)
    final_timestamp = node_rows[-1]["timestamp"] if node_rows else None
    final_node_storage_m3 = sum(measured(row["volume_m3"]) for row in node_rows if row["timestamp"] == final_timestamp)
    final_link_storage_m3 = sum(row["volume_m3"] for row in link_rows if row["timestamp"] == final_timestamp)
    actual_final_storage_m3 = final_node_storage_m3 + final_link_storage_m3
    drainage_report = report_balance["flow_routing"]
    right_in = sum(row["lateral_inflow_cms"] * row["interval_seconds"] for row in node_rows)
    right_flood = sum(row["flooding_cms"] * row["interval_seconds"] for row in node_rows)
    right_out = sum(row["total_inflow_cms"] * row["interval_seconds"] for row in node_rows if row["node_id"] == outfall_id)
    sampled = budget(right_in, right_flood + right_out, initial_drain_storage, actual_final_storage_m3)
    sampled.update(right_endpoint_inflow_m3=right_in, right_endpoint_flooding_m3=right_flood,
                   right_endpoint_outfall_m3=right_out)
    exchange = exchange_budget(net_capture, actual_generated_inflow_m3, actual_flooding_m3,
                               total_returned, total_unmapped)
    overflow_accounting_residual = exchange["overflow"]["residual_m3"]
    ledger = surface_budgets(surface.states, surface.initial_storage_m3)
    surface_residual = ledger[-1]["cumulative"]["residual_m3"]
    coupled = budget(surface.total_rainfall_m3 + other_inflows,
                     surface.total_coefficient_loss_m3 + surface.total_infiltration_loss_m3
                     + surface.total_boundary_outflow_m3 + actual_external_outflow_m3 + total_unmapped + hydraulic_losses,
                     surface.initial_storage_m3 + initial_drain_storage,
                     surface.states[-1]["stored_surface_water_m3"] + actual_final_storage_m3)
    global_residual = coupled["residual_m3"]
    volumes = defaultdict(lambda: [0., 0.])
    for row in node_rows:
        totals = volumes[row["node_id"]]
        totals[0] += row["lateral_inflow_volume_m3"]
        totals[1] += row["flooding_volume_m3"]
    component_budgets = []
    for c in components:
        key = c["component_id"]
        inflow = sum(volumes[n][0] for n in c["node_ids"])
        flooded = sum(volumes[n][1] for n in c["node_ids"])
        outflow = actual_external_outflow_m3 if outfall_id in c["node_ids"] else 0.
        component_budgets.append(dict(component_id=key, node_ids=c["node_ids"], boundary=c["boundary_type"],
            flooded_m3=flooded, outfall_m3=outflow,
            **budget(inflow, flooded + outflow, initial_by_component[key], final_by_component[key])))
    component_path = results / "component_interval_balance.csv"
    write_csv(component_path, component_trace.rows, list(component_trace.rows[0]))
    water_balance = {
        "component_intervals": component_path.relative_to(ROOT).as_posix(),
        "processing_script": SCRIPT_VERSION,
        "architecture": config["architecture"],
        "hydraulic_components": component_budgets,
        "surface_steps": ledger,
        "exchange_steps": exchange_steps(surface.states, node_rows, overflow_rows),
        "p3_intervals": [{"label": row["timestamp"], "relative_start_seconds": i*report_step,
                          "relative_end_seconds": (i+1)*report_step, "source_label_utc": row.get("timestamp_utc")}
                         for i, row in enumerate(rainfall_records)],
        "exchange": exchange,
        "inlet_reservations": exchange_trace,
        "sampled_drainage_budget": sampled,
        "swmm_solver": {"flow_routing_continuity_error_percent": native["routing_error"],
                        "native_volume_budget": native_budget, "external_inflow_m3": native["external_inflow"],
                        "native_flooding_m3": native["flooding"], "outfall_m3": native["outflow"],
                        "other_inflows_m3": other_inflows, "evaporation_and_seepage_m3": hydraulic_losses,
                        "hydraulic_substeps": len(step_lengths), "elapsed_seconds": sum(step_lengths),
                        "minimum_step_seconds": min(step_lengths), "maximum_step_seconds": max(step_lengths),
                        "printed_continuity_percent": drainage_report["continuity_error_percent"],
                        "printed_volume_residual_m3": drainage_report["computed_residual_m3_from_report_rounding"]},
        "surface_domain": {
            "source": "P3 dynamic surface routing",
            "initial_storage_m3": surface.initial_storage_m3,
            "rainfall_input_m3": surface.total_rainfall_m3,
            "coefficient_loss_m3": surface.total_coefficient_loss_m3,
            "infiltration_loss_m3": surface.total_infiltration_loss_m3,
            "boundary_outflow_m3": surface.total_boundary_outflow_m3,
            "reserved_for_capture_m3": surface.total_transfer_m3,
            "unused_capture_return_m3": unused_capture,
            "surface_to_drainage_transfer_m3": net_capture,
            "drainage_to_surface_return_m3": total_returned,
            "final_surface_storage_m3": surface.states[-1]["stored_surface_water_m3"] if surface.states else 0.0,
            "residual_m3": surface_residual,
            "equation": "initial + rainfall - coefficient_loss - infiltration - boundary_outflow - surface_to_drainage + drainage_to_surface = final_surface_storage + residual",
        },
        "drainage_domain": {
            "source": "Native per-node integrated admission, adaptive-step flooding and system outfall totals",
            "generated_inflow_m3": actual_generated_inflow_m3,
            "scheduled_surface_to_drainage_transfer_m3": surface.total_transfer_m3,
            "external_outflow_m3": actual_external_outflow_m3,
            "flooding_loss_m3": actual_flooding_m3,
            "mapped_overflow_return_m3": total_returned,
            "unmapped_overflow_m3": total_unmapped,
            "final_routing_storage_m3": actual_final_storage_m3,
            "report_section_values": drainage_report,
            "report_continuity_error_percent": drainage_report["continuity_error_percent"],
            "report_display_residual_m3": drainage_report["computed_residual_m3_from_report_rounding"],
            "output_table_residual_m3": sampled["residual_m3"],
            "overflow_accounting_residual_m3": overflow_accounting_residual,
            "equation": "output_table_residual_m3 uses right-endpoint samples only. Native volume terms are in swmm_solver.",
        },
        "coupled_domain": {
            **coupled,
            "global_residual_m3": global_residual,
            "mass_balance_tolerance_m3": config["validation"]["mass_balance_tolerance_m3"],
            "unexplained_residual_m3": global_residual,
            "interpretation": "Whole-domain closure includes external losses, unmapped flooding and net storage change. Internal capture and return cancel. The legacy unexplained_residual_m3 field aliases gross closure.",
        },
        "p3_reference": {
            "source_summary": str(paths["summary"].relative_to(ROOT)).replace("\\", "/"),
            "source_validation": str(paths["validation"].relative_to(ROOT)).replace("\\", "/"),
            "baseline_mass_balance_residual_m3": p3_summary["mass_balance_residual_m3"],
            "baseline_validation_status": p3_validation["test_status"],
        },
    }
    if abs(surface_residual) > float(config["validation"]["mass_balance_tolerance_m3"]):
        raise MassBalanceError(f"P6 surface balance residual {surface_residual} m3 exceeds tolerance")
    if abs(overflow_accounting_residual) > float(config["validation"]["mass_balance_tolerance_m3"]):
        raise MassBalanceError(f"P6 overflow accounting residual {overflow_accounting_residual} m3 exceeds tolerance")
    if abs(exchange["capture"]["residual_m3"]) > float(config["validation"]["mass_balance_tolerance_m3"]):
        raise MassBalanceError("Surface capture and sampled SWMM lateral inflow exceed the exchange tolerance")
    transfer_fields = ["timestamp", "connection_id", "surface_cell_id", "p4_node_id", "swmm_node_id", "transfer_volume_m3", "pre_transfer_surface_water_m3", "post_transfer_surface_water_m3", "configured_transfer_limit_m3", "configured_transfer_rate_cms", "remaining_node_capacity_before_m3", "source", "method"]
    overflow_fields = ["timestamp", "swmm_node_id", "connection_id", "surface_cell_id", "flooding_rate_cms_average", "overflow_volume_m3", "returned_to_surface_volume_m3", "unmapped_overflow_volume_m3", "boundary_source", "source"]
    transfer_fields.extend(["native_admitted_m3", "closing_reservation_m3", "final_refund_m3"])
    write_csv(transfer_path, surface.transfer_rows, transfer_fields)
    write_csv(overflow_path, overflow_rows, overflow_fields)
    node_fields = ["timestamp", "interval_seconds", "node_id", "depth_m", "head_m", "total_inflow_cms", "lateral_inflow_cms", "total_outflow_cms", "flooding_cms", "volume_m3", "flooding_volume_m3", "lateral_inflow_volume_m3"]
    link_fields = ["timestamp", "link_id", "flow_cms", "depth_m", "velocity_mps", "volume_m3"]
    write_csv(results / "swmm_node_timeseries.csv", node_rows, node_fields)
    write_csv(results / "swmm_link_timeseries.csv", link_rows, link_fields)
    depth_dir.mkdir(parents=True, exist_ok=True)
    preview.mkdir(parents=True, exist_ok=True)
    with rasterio.open(paths["dem"]) as template:
        profile = template.profile.copy()
        profile.update(dtype="float32", count=1, nodata=-9999.0, compress="deflate")
        maximum = np.zeros(dem.shape, dtype=np.float32)
        for state in surface.states:
            values = state["water_depth_m"].astype(np.float32)
            maximum = np.maximum(maximum, values)
            output = np.where(surface.valid, values, -9999.0).astype(np.float32)
            path = depth_dir / f"depth_{state['index']:04d}.tif"
            with rasterio.open(path, "w", **profile) as dataset:
                dataset.write(output, 1)
                dataset.update_tags(PRODUCT="P6 coupled surface depth", TIMESTAMP=state["timestamp"], CRS=config["surface_grid"]["crs"], SOURCE="P3_surface_plus_mapped_SWMM_overflow")
        with rasterio.open(results / "coupled_max_depth.tif", "w", **profile) as dataset:
            dataset.write(np.where(surface.valid, maximum, -9999.0), 1)
            dataset.update_tags(PRODUCT="P6 coupled maximum surface depth", CRS=config["surface_grid"]["crs"], SOURCE="P3_surface_plus_mapped_SWMM_overflow")
    connection_features = []

    for candidate in all_candidates:
        connection_features.append({"type": "Feature", "id": candidate["connection_id"], "properties": {key: value for key, value in candidate.items() if key not in {"geometry"}}, "geometry": candidate["geometry"]})
    (preview / "surface_drainage_connections.geojson").write_text(json.dumps({"type": "FeatureCollection", "name": "p6_surface_drainage_connections", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}, "features": connection_features}, indent=2) + "\n", encoding="utf-8")
    node_features = []
    for node_id, feature in {item["properties"]["node_id"]: item for item in load_json(paths["nodes"])["features"]}.items():
        node_features.append({"type": "Feature", "id": node_id, "properties": {"node_id": node_id, "p6_role": "simulated_swmm_node" if node_id in assessment["simulated_node_ids"] else "excluded_p4_node", "maximum_depth_m": max((row["depth_m"] for row in node_rows if row["node_id"] == node_id), default=0.0), "source": feature["properties"].get("source")}, "geometry": feature["geometry"]})
    (preview / "drainage_nodes_qa.geojson").write_text(json.dumps({"type": "FeatureCollection", "name": "p6_drainage_nodes", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}, "features": node_features}, indent=2) + "\n", encoding="utf-8")
    overflow_features = []
    for row in overflow_rows:
        candidate = next((item for item in candidates if item["connection_id"] == row["connection_id"]), None)
        if candidate is None:
            continue
        overflow_features.append({"type": "Feature", "id": f"{row['timestamp']}_{row['swmm_node_id']}", "properties": {key: value for key, value in row.items()}, "geometry": candidate["geometry"]})
    (preview / "swmm_overflow_locations.geojson").write_text(json.dumps({"type": "FeatureCollection", "name": "p6_swmm_overflow_locations", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}, "features": overflow_features}, indent=2) + "\n", encoding="utf-8")
    connection_path.parent.mkdir(parents=True, exist_ok=True)
    connection_path.write_text(json.dumps({"processing_script": SCRIPT_VERSION, "connections": all_candidates, "routing": config["transfer"]}, indent=2) + "\n", encoding="utf-8")
    summary = {
        "processing_script": SCRIPT_VERSION,
        "architecture": config["architecture"],
        "simulation_start": initial_timestamp,
        "simulation_end": final_timestamp,
        "coupling_timestep_seconds": report_step,
        "p3_routing_timestep_seconds": routing_config["timestep_seconds"],
        "p5_hydraulic_timestep_seconds": native_step,
        "hydraulic_observation_interval_seconds": hydraulic_step,
        "p5_run_id": paths["model"].parents[1].name, "p4_run_id": paths["nodes"].parents[1].name,
        "solver_profile": solver_profile, "mapping_mode": mode, "candidate_count": len(all_candidates),
        "verified_connections": sum(c["verified"] for c in all_candidates),
        "clock": "relative event seconds on an arbitrary SWMM epoch" if historical else "synthetic benchmark UTC",
        "numerical_diagnostics": routing_diagnostics(report),
        "surface_cells_participating": len(candidates),
        "p4_connection_candidates_used": len(candidates),
        "swmm_nodes_receiving_surface_inflow": len({row["swmm_node_id"] for row in surface.transfer_rows if row["native_admitted_m3"] > 0}),
        "total_surface_to_drainage_transfer_m3": net_capture,
        "total_drainage_to_surface_overflow_m3": total_returned,
        "unmapped_drainage_overflow_m3": total_unmapped,
        "final_surface_storage_m3": surface.states[-1]["stored_surface_water_m3"],
        "final_drainage_storage_m3": actual_final_storage_m3,
        "unexplained_residual_m3": global_residual,
        "raw_global_balance_residual_m3": global_residual,
        "swmm_solver_continuity_error_percent": native["routing_error"],
        "sampled_drainage_residual_m3": sampled["residual_m3"],
        "drainage_outflow_m3": actual_external_outflow_m3,
        "maximum_coupled_surface_depth_m": surface_total_depth,
        "maximum_coupled_surface_depth_timestamp": surface.maximum_depth_timestamp,
        "maximum_swmm_node": {"node_id": max_node_row.get("node_id"), "maximum_depth_m": max_node_row.get("depth_m", 0.0)},
        "p5_maximum_node_context": "drn_n_00044 remains assumption-driven; node depth is not converted directly to street depth.",
        "major_event_timestamps": sorted({row["timestamp"] for row in overflow_rows}),
        "rainfall": {"source": p3_summary["rainfall"]["source"], "historical": historical,
                    "event": p3_summary["rainfall"].get("id"), "steps": len(rainfall_records),
                    "total_input_m3": surface.total_rainfall_m3},
        "outputs": {"surface_to_swmm": str(transfer_path.relative_to(ROOT)).replace("\\", "/"), "swmm_to_surface": str(overflow_path.relative_to(ROOT)).replace("\\", "/"), "coupled_surface_depth": str(depth_dir.relative_to(ROOT)).replace("\\", "/"), "coupled_max_depth": str((results / "coupled_max_depth.tif").relative_to(ROOT)).replace("\\", "/"), "coupling_water_balance": str(balance_path.relative_to(ROOT)).replace("\\", "/"), "validation": str(validation_path.relative_to(ROOT)).replace("\\", "/")},
    }
    tolerance = float(config["validation"]["mass_balance_tolerance_m3"])
    # EPA massbal_getFlowError uses a tiny sentinel below one internal cubic foot.
    hydraulic_input = native_budget["input_m3"] + native_budget["initial_storage_m3"]
    hydraulic_output = native_budget["output_m3"] + native_budget["final_storage_m3"]
    denominator = hydraulic_input or hydraulic_output
    native_percent = (1e-6 if abs(native_budget["residual_m3"]) < 0.02832
                      else 100 * native_budget["residual_m3"] / denominator)
    volume_limit = max(tolerance, denominator * config["validation"]["solver_continuity_limit_percent"] / 100)
    water_balance["coupled_domain"]["solver_volume_limit_m3"] = volume_limit
    checks = water_balance["exchange_steps"]
    validation = {
        "native_solver_continuity_within_limit": abs(native["routing_error"]) <= config["validation"]["solver_continuity_limit_percent"],
        "native_component_totals_match": max(abs(actual_generated_inflow_m3 - native["external_inflow"]),
            abs(actual_flooding_m3 - native["flooding"]), abs(initial_drain_storage - native_budget["initial_storage_m3"]),
            abs(actual_final_storage_m3 - native_budget["final_storage_m3"])) <= tolerance,
        "native_and_coupled_ledgers_reconcile": abs(global_residual - native_budget["residual_m3"]) <= tolerance,
        "component_intervals_reconcile": component_trace.reconciles(component_budgets),
        "component_residuals_reconcile": abs(sum(c["residual_m3"] for c in component_budgets) - native_budget["residual_m3"]) <= tolerance,
        "each_surface_step_within_tolerance": all(abs(row["step"]["residual_m3"]) <= tolerance for row in ledger),
        "each_exchange_within_tolerance": all(abs(row["step"][direction]["residual_m3"]) <= tolerance
            for row in checks for direction in ("capture", "overflow")),
        "unrounded_solver_percent_matches_native_budget": abs(native["routing_error"] - native_percent) <= 1e-7,
        "whole_domain_within_solver_volume_limit": abs(global_residual) <= volume_limit,
        "test_status": "PASS",
        "surface_connection_candidates": len(candidates),
        "valid_p4_nodes": True,
        "valid_swmm_nodes": True,
        "valid_surface_cells": True,
        "unique_connection_ids": len({candidate["connection_id"] for candidate in candidates}) == len(candidates),
        "transfer_within_available_surface_water": all(row["transfer_volume_m3"] <= row["pre_transfer_surface_water_m3"] + 1e-9 for row in surface.transfer_rows),
        "transfer_within_node_capacity": all(0 <= row["transfer_volume_m3"] <= row["remaining_node_capacity_before_m3"] + 1e-9 for row in surface.transfer_rows),
        "exclusive_surface_forcing": abs(other_inflows) <= tolerance,
        "transfer_within_configured_capacity": all(row["transfer_volume_m3"] <= row["configured_transfer_limit_m3"] + 1e-9 for row in surface.transfer_rows),
        "no_negative_surface_water": all(np.all(state["water_depth_m"][surface.valid] >= 0).item() for state in surface.states),
        "no_negative_transfer_volumes": all(row["transfer_volume_m3"] >= -1e-12 for row in surface.transfer_rows),
        "timestamp_alignment_deterministic": all(abs((parse_timestamp(state["timestamp"]) - simulation_start).total_seconds() % report_step) < 1e-6 for state in surface.states),
        "no_duplicate_rainfall_counting": config["architecture"]["p5_subcatchment_rainfall_disabled"] and all(float(line.split()[-1]) == 0.0 for line in model.read_text(encoding="utf-8").splitlines() if line.startswith("SyntheticStorm")),
        "surface_mass_balance_within_tolerance": abs(surface_residual) <= float(config["validation"]["mass_balance_tolerance_m3"]),
        "overflow_accounting_within_tolerance": abs(overflow_accounting_residual) <= float(config["validation"]["mass_balance_tolerance_m3"]),
        "strict_global_volume_diagnostic": {"within_0_001_m3": abs(global_residual) <= tolerance,
            "residual_m3": global_residual, "tolerance_m3": tolerance},
        "capture_exchange_within_tolerance": abs(exchange["capture"]["residual_m3"]) <= float(config["validation"]["mass_balance_tolerance_m3"]),
        "p3_reference_validation_pass": p3_validation["test_status"] == "PASS",
        "p5_nodes_simulated": assessment["simulated_totals"]["nodes"],
        "p5_links_simulated": assessment["simulated_totals"]["links"],
        "p5_closed_terminal_assumptions_preserved": assessment["boundary_totals"]["closed_terminal_component_boundaries"] == 30,
        "outputs": {"surface_to_swmm": str(transfer_path.relative_to(ROOT)).replace("\\", "/"), "swmm_to_surface": str(overflow_path.relative_to(ROOT)).replace("\\", "/"), "summary": str(summary_path.relative_to(ROOT)).replace("\\", "/"), "water_balance": str(balance_path.relative_to(ROOT)).replace("\\", "/")},
        "limitations": ["P4 connection candidates are terrain-inferred and not surveyed inlets.", "Transfer capacity is a configurable model assumption, not a municipal capacity.", "The derived coupling SWMM input disables rainfall and uses generated inflows from P3 surface excess.", "SWMM flooding without a mapped P4 surface connection is recorded but not placed on the surface.", "P5 node depth is not interpreted as surface flood depth."],
    }
    selected = (mode == production["mapping_mode"] == "verified-only"
                and summary["p5_run_id"] == production["p5_run"]
                and solver_profile == production["solver_profile"])
    unresolved = sorted(component_trace.unresolved)
    nonconvergence = summary["numerical_diagnostics"]["nonconverging_steps_percent"]
    failed_steps = len(failed_step_ends_ms)
    failure_percent = 100 * failed_steps / len(step_lengths)
    summary["numerical_diagnostics"].update(hydraulic_steps=len(step_lengths),
        nonconverging_steps=failed_steps, nonconverging_steps_percent_unrounded=failure_percent,
        nonconverging_step_ends_ms=failed_step_ends_ms)
    validation["nonconverging_step_count_matches_report"] = abs(failure_percent - nonconvergence) <= 0.0050001
    local_pass = not unresolved and not component_trace.interval_exceedances
    if selected:
        validation["production_hydraulics_within_limits"] = local_pass and failed_steps == 0
        validation["within_verified_zero_transfer_envelope"] = (
            not candidates and net_capture == 0 and total_returned == 0)
    validation["test_status"] = "PASS" if all(v for v in validation.values() if isinstance(v, bool)) else "FAIL"
    summary["hydraulic_qualification"] = {
        "use": ("production" if validation["test_status"] == "PASS" else "rejected") if selected else "diagnostic_only",
        "local_continuity_exceedances": unresolved, "reported_nonconverging_steps_percent": nonconvergence,
        "interval_continuity_exceedances": sorted(component_trace.interval_exceedances),
        "component_continuity_pass": local_pass,
        "aggregate_continuity_pass": validation["native_solver_continuity_within_limit"],
        "field_validated": False}
    summary.update(run_id=run_id, validation_status=validation["test_status"], p3_run_id=p3_summary.get("run_id"))
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    balance_path.write_text(json.dumps(water_balance, indent=2) + "\n", encoding="utf-8")
    validation_path.write_text(json.dumps(validation, indent=2) + "\n", encoding="utf-8")
    return {"summary": summary, "validation": validation}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--p3-run", required=True)
    parser.add_argument("--p5-run", help="Defaults to the validated P5 run in coupling_production.json")
    parser.add_argument("--mapping-mode", choices=MAPPING_MODES)
    parser.add_argument("--solver-profile", choices=load_json(CONFIG_PATH)["drainage_model"]["solver_profiles"])
    args = parser.parse_args()
    result = run_coupling(args.p3_run, args.p5_run, args.mapping_mode, args.solver_profile)
    print(json.dumps(result["summary"], indent=2))
    if result["validation"]["test_status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
