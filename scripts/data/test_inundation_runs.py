"""Small end-to-end flood evaluation fixtures with known space, time and storage."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

import generate_inundation as p7
from run_manifest import checksum
from verify_inundation import verify


def save(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body))
    return path


def grid(path, array, stamp=None, *, shift=0, crs=32643):
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=2, width=3, count=1, dtype="float32",
                       nodata=-9999, transform=from_origin(788000+shift, 1431700, 30, 30), crs=f"EPSG:{crs}") as ds:
        ds.write(array.astype("float32"), 1)
        if stamp:
            ds.update_tags(TIMESTAMP=stamp)
    return path


@pytest.fixture
def event(tmp_path, monkeypatch):
    config = p7.load_json(p7.CONFIG_PATH)
    config["depth_threshold_m"] = 0.125
    config["risk_classification"]["none"]["maximum_depth_m_exclusive"] = 0.125
    config["risk_classification"]["shallow"]["minimum_depth_m"] = 0.125
    monkeypatch.setattr(p7, "ROOT", tmp_path)
    monkeypatch.setattr(p7, "CONFIG_PATH", save(tmp_path/"config/inundation.json", config))
    monkeypatch.setattr(p7, "STUDY_AREA_PATH", save(tmp_path/"config/study_area.json", {}))
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    values = [np.array([[.125, 0, -9999], [0, 0, 0]]), np.array([[0., .25, -9999], [.5, 0, 0]])]
    stamps = [(start+timedelta(seconds=300*i)).isoformat() for i in range(3)]
    storage = [v[v>=0].sum()*900 for v in values]
    def artifact(path):
        return dict(path=path.relative_to(tmp_path).as_posix(), sha256=checksum(path))
    p3 = str(uuid4())
    folder = tmp_path/"data/runs"/p3/"results"
    frames = [grid(folder/f"depth_{i}.tif", v, stamps[i]) for i,v in enumerate(values)]
    dem = grid(folder/"dem.tif", np.where(values[0]>=0, 100., -9999))
    peak = grid(folder/"max_depth.tif", np.maximum(*values))
    rows = [dict(index=i,timestamp=stamps[i],stored_surface_water_m3=storage[i],
                 depth_file=artifact(path)["path"]) for i,path in enumerate(frames)]
    s3 = save(folder/"summary.json", dict(run_id=p3, processing_script="fixture", steps=2,
              parameters={"timestep_seconds":300}, time_series=rows, rainfall={"source":"synthetic_test"},
              coupling_input={"dem":artifact(dem)["path"]}, outputs={"max_depth":artifact(peak)["path"]}))
    v3 = save(folder/"p3_validation.json", {"test_status":"PASS"})
    m3 = save(folder.parent/"manifest.json", dict(stage="P3", run_id=p3, status="succeeded",
              outputs=[artifact(p) for p in [s3,v3,dem,peak,*frames]]))
    p6 = str(uuid4())
    six = tmp_path/"data/runs"/p6/"coupling/results"
    f6 = [grid(six/f"coupled_surface_depth/depth_{i:04d}.tif", values[min(i,1)], stamps[i]) for i in range(3)]
    m6 = grid(six/"coupled_max_depth.tif", np.maximum(*values))
    s6 = save(six/"coupling_summary.json", dict(run_id=p6,p3_run_id=p3, p4_run_id="fixture", p5_run_id="fixture",
              validation_status="PASS", mapping_mode="verified-only", coupling_timestep_seconds=300,
              verified_connections=0,surface_cells_participating=0,processing_script="fixture",
              swmm_solver_continuity_error_percent=0,numerical_diagnostics={"nonconverging_steps_percent":0}))
    w6 = save(six/"coupling_water_balance.json", {"surface_steps":[dict(timestamp=t,step={"final_storage_m3":storage[min(i,1)]})
              for i,t in enumerate(stamps)]})
    v6 = save(six/"p6_validation.json", {"test_status":"PASS"})
    save(six.parents[1]/"manifest.json", dict(run_id=p6,stage="P6",status="succeeded",
         configuration=dict(p3_run=p3,mapping_mode="verified-only"),inputs=[artifact(m3)],
         outputs=[artifact(p) for p in [m6,s6,w6,v6,*f6]]))
    return tmp_path, p3, p6


@pytest.mark.parametrize("which", [1,2])
def test_known_event(event, which):
    root = event[0]
    s = p7.run(event[which])
    assert s["event_seconds"] == 600 and s["maximum_flood_depth"]["value_m"] == .5
    assert s["maximum_inundated_area"]["value_m2"] == 1800
    assert s["ever_inundated_area_m2"] == 2700 and s["hotspot_area_m2"] == 900
    assert s["max_raster_ledger_difference_m3"] == 0 and s["field_validation"] == "unavailable"
    assert s["mapping_mode"] == ("surface-only" if which == 1 else "verified-only")
    for name, expected in [
        ("first_exceedance_raster", [[0,300,-9999],[300,-1,-1]]),
        ("duration_raster", [[300,300,-9999],[300,0,0]]),
        ("risk_class_raster", [[1,2,255],[3,0,0]])]:
        with rasterio.open(root/s["outputs"][name]) as ds:
            np.testing.assert_array_equal(ds.read(1),expected)
            assert ds.tags()["SOURCE_RUN_ID"] == event[which]
    assert verify(root,s["run_id"])["ever_wet_cells"] == 3


@pytest.mark.parametrize("fault", ["negative","nan","crs","affine","mask","raster_time","volume",
                                   "gap","missing","hash","failed","baseline","mode","maximum"])
def test_invalid_event_fails_with_manifest(event, fault):
    root,p3,p6 = event
    source = p6 if fault in ("baseline","mode") else p3
    folder = root/"data/runs"/source
    manifest_path = folder/"manifest.json"
    m = p7.load_json(manifest_path)
    path = folder/"results/depth_0.tif"
    if fault in ("volume","gap","missing","mode"):
        path = folder/("coupling/results/coupling_summary.json" if fault == "mode" else "results/summary.json")
        data = p7.load_json(path)
        if fault == "volume":
            data["time_series"][0]["stored_surface_water_m3"] += 2
        elif fault == "gap":
            data["time_series"][1]["timestamp"] = data["time_series"][0]["timestamp"]
        elif fault == "mode":
            data["surface_cells_participating"] = 1
        else:
            data["time_series"].pop()
        save(path,data)
    elif fault == "failed":
        m["status"] = "validation_failed"
    elif fault == "hash":
        path.write_bytes(b"damaged")
    else:
        if fault == "baseline":
            path = folder/"coupling/results/coupled_surface_depth/depth_0000.tif"
        if fault == "maximum":
            path = folder/"results/max_depth.tif"
        with rasterio.open(path) as ds:
            a,t = ds.read(1),ds.tags().get("TIMESTAMP")
        if fault in ("negative","nan","mask","maximum"):
            a[0,0] = {"negative":-0.001,"nan":np.nan,"mask":-9999,"maximum":0.75}[fault]
        if fault == "baseline":
            a[0,:2] = a[0,:2][::-1]
        grid(path,a,"wrong" if fault == "raster_time" else t,
             crs=4326 if fault=="crs" else 32643,shift=int(fault=="affine"))
    if fault not in ("hash","failed"):
        next(r for r in m["outputs"] if root/r["path"] == path)["sha256"] = checksum(path)
    save(manifest_path,m)
    with pytest.raises(ValueError):
        p7.run(source)
    failures = [p7.load_json(f) for f in (root/"data/runs").glob("*/manifest.json")]
    assert any(v["stage"] == "P7" and v["status"] == "failed" for v in failures)


@pytest.mark.parametrize("value", [float("nan"),0,-0.1,0.2])
def test_invalid_threshold_or_class_ranges(value):
    config = p7.load_json(p7.CONFIG_PATH)
    config["depth_threshold_m"] = value
    with pytest.raises(ValueError):
        p7.validate_config(config)


def test_terminal_settlement_records_first_sample_without_adding_time():
    valid = np.array([True, True, False])
    first = np.full(3, -1.)
    duration = np.zeros(3)
    for time, seconds, values in [(0,300,[0,0,20]),(300,300,[0,.5,20]),(600,0,[.5,0,20])]:
        p7.threshold_state(np.array(values),valid,.5,time,seconds,first,duration)
    np.testing.assert_array_equal(first,[600,300,-1])
    np.testing.assert_array_equal(duration,[0,300,0])
