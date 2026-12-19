import csv

import pytest

import road_passability as passability
from coupling_inputs import load_json
from road_flood_impact import assess
from road_flood_interface import integrate
from test_road_flood_impact import output_hashes
from test_road_flood_interface import event, network, save


POLICY = load_json(passability.ROOT/"config/road_passability.json")


@pytest.mark.parametrize("coverage,depth,fraction,expected", [
    ("full",0.,0.,"Passable"), ("full",.05,.01,"Restricted"), ("full",.01,.01,"Restricted"),
    ("full",.3,.01,"Impassable"), ("partial",0.,0.,"Unknown"), ("partial",.1,.1,"Unknown"),
    ("partial",.35,.1,"Impassable"), ("nodata",None,None,"Unknown"),
    ("out_of_domain",None,None,"Unknown"), ("unknown",None,None,"Unknown"), ("full",None,None,"Unknown")])
def test_status(coverage, depth, fraction, expected):
    assert passability.classify(coverage, depth, fraction, 0, POLICY)[0] == expected


def test_proportion_and_duration_gates():
    policy = dict(POLICY, impassable_min_affected_proportion=.4, impassable_min_known_wet_seconds=300)
    for fraction, seconds, status in [(.4,300,"Impassable"), (.39,300,"Restricted"),
                                      (.4,299,"Restricted"), (.4,None,"Unknown")]:
        assert passability.classify("full", .3, fraction, seconds, policy)[0] == status
    for key, value in [("restricted_depth_m",0), ("impassable_depth_m",.04),
                       ("impassable_min_known_wet_seconds",float("nan")), ("impassable_min_affected_proportion",1.1)]:
        with pytest.raises(ValueError):
            passability.validate_policy(dict(policy, **{key:value}))


def test_explicit_unknown_and_missing_length():
    row = dict(coverage="full", max_depth_m=0, known_flooded_proportion=0, known_flooded_length_m=0,
               flood_status="unknown")
    assert passability.decision(row, "sample", 0, POLICY, {})["passability"] == "Unknown"
    row.update(flood_status="non_flooded", known_flooded_length_m=None)
    assert passability.decision(row, "sample", 0, POLICY, {})["passability"] == "Unknown"


@pytest.fixture
def assessment(network):
    root, run = network
    iid = assess(root, integrate(root, run))
    cfg = dict(POLICY, restricted_depth_m=.1, impassable_depth_m=.2,
               impassable_min_affected_proportion=.25, impassable_min_known_wet_seconds=600)
    save(root/"config/road_passability.json", cfg)
    return root, iid, passability.assess(root, iid)


def test_products_and_replay(assessment):
    root, iid, run = assessment
    base = root/"data/runs"
    original = load_json(base/iid/"road_impact/segment_event.geojson")
    out = base/run/"passability"
    features = load_json(out/"segment_event.geojson")["features"]
    for before, after in zip(original["features"], features, strict=True):
        assert before["id"] == after["id"] and before["geometry"] == after["geometry"]
        props = after["properties"]
        assert all(props[k] == v for k,v in before["properties"].items())
        assert props["policy_sha256"] and props["impact_run_id"] == iid and props["criterion"]
    assert [f["properties"]["passability"] for f in features] == ["Impassable","Unknown","Unknown","Unknown","Passable"]
    with (out/"timeseries.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["segment_id"] == "1_0"]
    assert [float(r["known_wet_seconds"]) for r in rows] == [0,300,600]
    assert [r["passability"] for r in rows] == ["Unknown","Unknown","Impassable"]
    stats = load_json(out/"summary.json")["event"]
    assert sum(s["segments"] for s in stats.values()) == 5
    assert sum(s["physical_length_m"] for s in stats.values()) == pytest.approx(165)
    assert stats["Impassable"]["physical_length_m"] == pytest.approx(90)
    assert output_hashes(base/run) == output_hashes(base/passability.assess(root, iid))
