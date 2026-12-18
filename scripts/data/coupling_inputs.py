"""Resolve validated upstream runs and read the interval runoff contract for P6."""
from datetime import datetime, timedelta, timezone
import json
from uuid import UUID

import numpy as np

from run_manifest import checksum


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def upstream(root, stage, run_id):
    folder = root / "data/runs" / str(UUID(run_id))
    manifest = load_json(folder / "manifest.json")
    if (manifest["stage"], manifest["run_id"], manifest["status"]) != (stage, run_id, "succeeded"):
        raise ValueError(f"Expected a successful {stage} run {run_id}")
    return folder, manifest


def attested(root, manifest, path, section):
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Upstream artifact outside the repository")
    name = path.relative_to(root).as_posix()
    records = [r for r in manifest[section] if r["path"] == name]
    if len(records) != 1 or checksum(path) != records[0]["sha256"]:
        raise ValueError(f"Missing or changed {manifest['stage']} {section} artifact {name}")
    return path


def resolve(root, p3_id, p5_id):
    p3, m3 = upstream(root, "P3", p3_id)
    p5, m5 = upstream(root, "P5", p5_id)
    p4, m4 = upstream(root, "P4", m5["configuration"]["p4_validation_run"])
    paths = {f"{stage}_manifest": folder / "manifest.json" for stage, folder in
             (("p3", p3), ("p4", p4), ("p5", p5))}
    for name, manifest, path in (
            ("summary", m3, p3/"results/summary.json"), ("validation", m3, p3/"results/p3_validation.json"),
            ("nodes", m4, p4/"validation/drainage_nodes.geojson"), ("links", m4, p4/"validation/drainage_links.geojson"),
            ("network_validation", m4, p4/"validation/p4_validation.json"),
            ("model", m5, p5/"models/bellandur_prototype.inp"), ("mapping", m5, p5/"metadata/p4_to_swmm_mapping.json"),
            ("assessment", m5, p5/"metadata/component_assessment.json"), ("p5_validation", m5, p5/"results/p5_validation.json")):
        paths[name] = attested(root, manifest, path, "outputs")
    for name in ("validation", "network_validation", "p5_validation"):
        if load_json(paths[name])["test_status"] != "PASS":
            raise ValueError(f"Upstream validation failed: {name}")
    for name in ("nodes", "links"):
        attested(root, m5, paths[name], "inputs")
    paths["connections"] = attested(root, m4, root/"data/drainage/processed/surface_drainage_connections.geojson", "inputs")
    summary = load_json(paths["summary"])
    contract = summary.get("coupling_input")
    if not contract or summary["run_id"] != p3_id or contract["units"] != "m per interval":
        raise ValueError("P6 needs a P3 run with interval rainfall-excess outputs in metres")
    paths["excess"] = attested(root, m3, p3/"results/rainfall_excess_m.tif", "outputs")
    if paths["excess"] != root / contract["rainfall_excess"]:
        raise ValueError("Rainfall-excess path disagrees with P3 manifest")
    dem = root / contract["dem"]
    paths["dem"] = attested(root, m3, dem, "outputs" if dem.is_relative_to(p3) else "inputs")
    paths["direction"] = attested(root, m3, root / summary["terrain_hydrology"]["products"]["flow_direction"]["file"], "outputs")
    attested(root, m3, root / "config/surface_routing.json", "inputs")
    return paths


def interval_clock(summary, seconds):
    rows = summary["time_series"]
    if not rows or len(rows) != summary["steps"]:
        raise ValueError("Incomplete P3 time series")
    historical = summary["rainfall"].get("mode") == "historical_observation_derived"
    # The historical source labels do not establish absolute interval edges.
    start = datetime(2000, 1, 1, tzinfo=timezone.utc) if historical else datetime.fromisoformat(rows[0]["timestamp"])
    for i, row in enumerate(rows):
        if historical:
            aligned = (row["relative_start_seconds"], row["relative_end_seconds"]) == (i*seconds, (i+1)*seconds)
        else:
            aligned = datetime.fromisoformat(row["timestamp"]) == start + timedelta(seconds=i*seconds)
        if row["index"] != i or not aligned:
            raise ValueError("P3 forcing has missing, duplicate or displaced intervals")
    return start, historical


def interval_excess(dataset, index, record, mask, area):
    band = index + 1
    if dataset.units[index] != "m" or dataset.descriptions[index] != record["timestamp"]:
        raise ValueError("P3 excess band units or interval label mismatch")
    if not np.array_equal(dataset.read_masks(band) != 0, mask):
        raise ValueError("P3 excess and terrain masks differ")
    values = np.where(mask, dataset.read(band), 0.0)
    rain, coefficient, infiltration, net = (float(record[k]) for k in (
        "rainfall_input_m3", "coefficient_loss_m3", "infiltration_loss_m3", "surface_water_input_m3"))
    if (not np.isfinite(values).all() or np.any(values < 0) or
            not np.all(np.isfinite([rain, coefficient, infiltration, net])) or min(rain, coefficient, infiltration, net) < 0 or
            abs(rain-coefficient-infiltration-net) > 1e-6 or abs(float(values.sum())*area-net) > 1e-6):
        raise ValueError("P3 rainfall-excess volume disagrees with its interval ledger")
    return values
