import csv
import math

import numpy as np
import pytest

from coupling_inputs import load_json
from road_flood_interface import integrate
from road_flood_impact import Segment, assess
from run_manifest import checksum
from test_road_flood_interface import event, network, save


def test_weighted_mean_and_partial_dry(network):
    root, _ = network
    cfg = load_json(root/"config/inundation.json")
    road = Segment({"properties":{"segment_length_m":40}}, [(0,0,5), (0,1,15)], 20, 0, 20)
    values = np.array([[.125, .5]])
    result = road.exposure(values, cfg)
    assert result["mean_depth_m"] == .40625
    assert result["max_depth_m"] == .5 and result["severity"] == "deep"
    assert result["known_flooded_proportion"] == .5 and result["flooded_proportion_of_covered"] == 1
    dry = road.exposure(values*0, cfg)
    assert dry["coverage"] == "partial" and dry["flood_status"] == "unknown"
    assert dry["max_depth_m"] == 0 and dry["known_flooded_length_m"] == 0


def output_hashes(folder):
    manifest = load_json(folder/"manifest.json")
    assert manifest["status"] == "succeeded"
    hashes = {}
    for record in manifest["outputs"]:
        path = folder.parents[2]/record["path"]
        assert checksum(path) == record["sha256"]
        hashes[path.name] = record["sha256"]
    return hashes


def test_fully_wet_proportion_uses_conserved_length():
    lengths = [.1, .2, .3]
    whole = math.fsum(lengths)
    cells = [(0, i, length) for i, length in enumerate(lengths)]
    seg = Segment({"properties":{"segment_length_m":whole}}, cells, whole, 0, 0)
    cfg = {"depth_threshold_m":.05, "risk_classification":{
        name:dict(code=i, minimum_depth_m=v) for i, (name,v) in
        enumerate(zip(("none","shallow","moderate","deep"), (0,.05,.15,.3)))}}
    wet = seg.exposure(np.ones((1,3)), cfg)
    assert wet["known_flooded_proportion"] == wet["flooded_proportion_of_covered"] == 1


def test_temporal_and_event_products(network):
    root, run = network
    runs = root/"data/runs"
    spatial = integrate(root, run)
    impact = runs/assess(root, spatial)
    out = impact/"road_impact"
    features = {f["id"]:f for f in load_json(out/"segment_event.geojson")["features"]}
    main = features["1_0"]["properties"]
    assert main["segment_length_m"] == pytest.approx(90)
    assert main["outside_length_m"] == pytest.approx(15) and main["nodata_length_m"] == pytest.approx(15)
    assert main["known_flooded_length_m"] == pytest.approx(60)
    assert main["known_flooded_proportion"] == pytest.approx(2/3)
    assert main["mean_depth_m"] == pytest.approx(.1875) and main["max_depth_m"] == .25
    assert main["severity"] == "moderate" and main["coverage"] == "partial"
    assert main["known_flood_duration_s"] == 600
    assert main["p7_run_id"] == run and main["event_id"] is None
    for id_, coverage in [("1_1","unknown"), ("2_0","out_of_domain"), ("3_0","nodata")]:
        props = features[id_]["properties"]
        assert props["coverage"] == coverage and props["flood_status"] == "unknown"
        assert all(props[k] is None for k in ("max_depth_m","mean_depth_m","severity","known_flooded_length_m",
                                               "known_flooded_proportion","known_flood_duration_s"))
    dry = features["4_0"]["properties"]
    assert dry["coverage"] == "full" and dry["flood_status"] == "non_flooded"
    assert dry["max_depth_m"] == dry["known_flood_duration_s"] == 0
    with (out/"segment_timeseries.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if r["segment_id"] == "1_0"]
    assert [float(r["known_flooded_length_m"]) for r in rows] == pytest.approx([30,30,30])
    assert [float(r["mean_depth_m"]) for r in rows] == pytest.approx([.0625,.125,.125])
    assert [r["severity"] for r in rows] == ["shallow","moderate","moderate"]
    assert float(rows[-1]["represented_seconds"]) == 0
    assert main["first_flood_timestamp"] == rows[0]["timestamp"] and main["peak_depth_timestamp"] == rows[1]["timestamp"]
    summary = load_json(out/"network_summary.json")
    assert summary["event_maximum"]["known_flooded_length_m"] == pytest.approx(60)
    assert summary["frames"][1]["known_flooded_length_m"] == pytest.approx(30)
    assert summary["event_maximum"]["segments_by_flood_status"] == {"unknown":3, "non_flooded":1, "flooded":1}
    repeated = integrate(root, run)
    assert output_hashes(runs/spatial) == output_hashes(runs/repeated)
    assert output_hashes(impact) == output_hashes(runs/assess(root, repeated))


def test_override_and_input_attestation(network):
    root, run = network
    spatial = integrate(root, run)
    cfg = load_json(root/"config/inundation.json")
    cfg["depth_threshold_m"] = .14
    cfg["risk_classification"]["none"]["maximum_depth_m_exclusive"] = .14
    cfg["risk_classification"]["shallow"]["minimum_depth_m"] = .14
    override = save(root/"config/override.json", cfg)
    out = root/"data/runs"/assess(root, spatial, override)
    props = load_json(out/"road_impact/segment_event.geojson")["features"][0]["properties"]
    assert props["known_flood_duration_s"] == 300 and props["known_flooded_length_m"] == pytest.approx(30)
    assert load_json(out/"manifest.json")["configuration"]["override"] == cfg
    cfg["depth_threshold_m"] = -1
    save(override, cfg)
    with pytest.raises(ValueError, match="positive"):
        assess(root, spatial, override)
    path = root/"data/runs"/spatial/"interface/intersections.csv"
    path.write_text("invalid")
    with pytest.raises(ValueError, match="changed"):
        assess(root, spatial)
