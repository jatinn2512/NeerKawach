"""Select a successful, checksummed event and define the time represented by each depth frame."""
from datetime import datetime, timedelta
import math
from uuid import UUID

from coupling_inputs import attested, interval_clock, load_json, upstream


def select_event(root, source_id):
    folder = root / "data/runs" / str(UUID(source_id))
    stage = load_json(folder/"manifest.json")["stage"]
    if stage not in {"P3", "P6"}:
        raise ValueError("P7 requires a P3 or P6 source")
    _, source = upstream(root, stage, source_id)
    p3_id = source_id if stage == "P3" else source["configuration"]["p3_run"]
    p3_folder, p3 = upstream(root, "P3", p3_id)
    files = {folder/"manifest.json", p3_folder/"manifest.json"}

    def checked(parent, path, section="outputs"):
        files.add(attested(root, parent, path, section))
        return path

    ps = load_json(checked(p3, p3_folder/"results/summary.json"))
    if ps["run_id"] != p3_id or load_json(checked(p3, p3_folder/"results/p3_validation.json"))["test_status"] != "PASS":
        raise ValueError("Invalid P3 summary or validation")
    dt = ps["parameters"]["timestep_seconds"]
    if not math.isfinite(dt) or dt <= 0:
        raise ValueError("Invalid P3 interval length")
    start, historical = interval_clock(ps, dt)
    dem_name = ps.get("coupling_input", {}).get("dem") or ps.get("terrain_hydrology", {}).get("source_dem")
    if not dem_name:
        raise ValueError("P3 must identify its working terrain to verify the depth grid")
    dem = root/dem_name
    checked(p3, dem, "outputs" if dem.is_relative_to(p3_folder) else "inputs")
    provenance = dict(source_phase=stage, source_run_id=source_id, p3_run_id=p3_id,
                      rainfall_source=ps["rainfall"]["source"], historical=historical,
                      event=ps["rainfall"].get("id"), clock="relative" if historical else "synthetic UTC",
                      mapping_mode="surface-only", source_processing_script=ps["processing_script"])
    frames = []
    if stage == "P6":
        checked(source, p3_folder/"manifest.json", "inputs")
        results = folder/"coupling/results"
        summary = load_json(checked(source, results/"coupling_summary.json"))
        balance = load_json(checked(source, results/"coupling_water_balance.json"))
        validation = load_json(checked(source, results/"p6_validation.json"))
        mode = source["configuration"]["mapping_mode"]
        if (summary["validation_status"] != "PASS" or validation["test_status"] != "PASS"
                or summary["run_id"] != source_id or summary["p3_run_id"] != p3_id
                or summary["mapping_mode"] != mode or mode not in {"verified-only", "provisional-benchmark"}
                or (mode == "verified-only" and summary["surface_cells_participating"] > summary["verified_connections"])
                or summary["coupling_timestep_seconds"] != dt
                or len(balance["surface_steps"]) != ps["steps"]+1):
            raise ValueError("Inconsistent P6 provenance or incomplete settlement")
        provenance.update(mapping_mode=mode, verified_connections=summary["verified_connections"],
                          active_associations=summary["surface_cells_participating"], p4_run_id=summary["p4_run_id"],
                          p5_run_id=summary["p5_run_id"], solver_profile=summary.get("solver_profile", "p5"),
                          solver_continuity_percent=summary["swmm_solver_continuity_error_percent"],
                          nonconverging_steps_percent=summary["numerical_diagnostics"]["nonconverging_steps_percent"],
                          source_processing_script=summary["processing_script"])
        for i, row in enumerate(balance["surface_steps"]):
            terminal = i == ps["steps"]
            if datetime.fromisoformat(row["timestamp"]) != start + timedelta(seconds=i*dt):
                raise ValueError("P6 clock disagrees with P3 event intervals")
            baseline = None
            if mode == "verified-only" and not summary["surface_cells_participating"]:
                baseline = checked(p3, root/ps["time_series"][min(i, ps["steps"]-1)]["depth_file"])
            frames.append(dict(path=checked(source, results/f"coupled_surface_depth/depth_{i:04d}.tif"),
                               timestamp=row["timestamp"], storage=row["step"]["final_storage_m3"], baseline=baseline,
                               sample_s=i*dt, interval_start_s=i*dt, weight_s=0 if terminal else dt))
        maximum = checked(source, results/"coupled_max_depth.tif")
    else:
        for i, row in enumerate(ps["time_series"]):
            frames.append(dict(path=checked(source, root/row["depth_file"]), timestamp=row["timestamp"],
                               storage=row["stored_surface_water_m3"], baseline=None,
                               sample_s=(i+int(historical))*dt, interval_start_s=i*dt, weight_s=dt))
        maximum = checked(source, root/ps["outputs"]["max_depth"])
    if len({f["path"] for f in frames}) != len(frames):
        raise ValueError("Duplicate depth frame reference")
    return provenance, frames, maximum, dem, sorted(files)
