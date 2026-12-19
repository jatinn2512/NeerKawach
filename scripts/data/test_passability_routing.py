from pathlib import Path

import pytest

from coupling_inputs import load_json
from passability_routing import EVENT, PassabilityRouter, route_run, validate_policy
from route_flood_safe import Edge, RoadGraph, haversine_m, polyline_length_m
from test_road_passability import assessment, event, network, output_hashes, save


ROOT = Path(__file__).resolve().parents[2]
POLICY = load_json(ROOT/"config/passability_routing.json")


def diamond(direct, other="Passable", **overrides):
    # The direct edge and the two-edge detour belong to the same OSM way.
    nodes = {"A":(77.,13.), "B":(77.001,13.), "C":(77.0005,13.0005), "D":(77.01,13.)}
    edges, mapped = {}, {}
    outgoing = {node:[] for node in nodes}
    for i, (a,b,status) in enumerate([("A","B",direct), ("A","C",other), ("C","B",other)]):
        eid = f"1_{i}"
        line = (nodes[a],nodes[b])
        edges[eid] = Edge(eid,a,b,"1","way/1","service","","yes","",line,haversine_m(*line))
        outgoing[a].append(eid)
        depth = {"Passable":0., "Restricted":.15, "Impassable":.35, "Unknown":None}[status]
        fraction = None if depth is None else float(depth > 0)
        mapped[eid] = dict(segment_id=eid, road_id="way/1", passability=status,
                           coverage="nodata" if depth is None else "full", max_depth_m=depth,
                           known_flooded_proportion=fraction,
                           known_flooded_length_m=None if depth is None else fraction*edges[eid].length_m)
    graph = RoadGraph(nodes, edges, outgoing, Path("fixture.graphml"))
    return PassabilityRouter({"snap_tolerance_m":10}, {}, graph, "frame", mapped, dict(POLICY, **overrides), .3)


def route(engine, a="A", b="B"):
    return engine.route(engine.graph.nodes[a], engine.graph.nodes[b], "frame")


@pytest.mark.parametrize("status", ["Impassable","Restricted","Unknown"])
def test_eligible_directed_detour(status):
    engine = diamond(status)
    comparison = route(engine)
    assert comparison["baseline"]["edge_ids"] == ["1_0"]
    path = comparison["flood_aware"]
    assert path["edge_ids"] == ["1_1","1_2"] and path["passability"] == "Passable"
    assert path["distance_m"] > comparison["baseline"]["distance_m"]
    assert [s["segment_id"] for s in path["ordered_segments"]] == path["edge_ids"]
    line = engine.to_geojson(comparison)["features"][1]["geometry"]["coordinates"]
    assert polyline_length_m(line) == pytest.approx(path["distance_m"])
    assert line == [list(engine.graph.nodes[k]) for k in ("A","C","B")]
    assert route(engine, "B","A")["status"] == "no_route"
    assert route(engine, "A","D")["status"] == "no_route"
    assert route(engine) == comparison


def test_policy_exclusions_and_costs():
    engine = diamond("Restricted","Impassable", restricted_penalty_factor=2.)
    path = route(engine)["flood_aware"]
    assert path["passability"] == "Restricted" and path["route_cost"] == pytest.approx(3*path["distance_m"])
    blocked = route(diamond("Restricted","Impassable", restricted_policy="exclude"))
    assert blocked["status"] == "no_flood_aware_route"
    assert blocked["flood_aware"]["distance_m"] is None and blocked["baseline"]["passability"] == "Restricted"
    excluded = route(diamond("Unknown","Impassable"))
    assert excluded["status"] == "no_flood_aware_route"
    allowed = route(diamond("Unknown","Impassable", unknown_policy="penalize", unknown_cost_multiplier=4))
    path = allowed["flood_aware"]
    assert path["passability"] == "Unknown" and path["warnings"] and path["maximum_depth_m"] is None
    assert path["route_cost"] == pytest.approx(4*path["distance_m"])
    for key, bad in [("unknown_policy","passable"), ("unknown_cost_multiplier",1), ("restricted_penalty_factor",float("nan"))]:
        with pytest.raises(ValueError):
            validate_policy(dict(POLICY, **{key:bad}))


def test_run_join_timestamps_geometry_and_replay(assessment):
    root, _, pid = assessment
    config_path = root/"config/routing.json"
    config = load_json(config_path)
    config.update(snap_tolerance_m=2, study_area_config="config/study_area.json")
    save(config_path, config)
    save(root/"config/passability_routing.json", POLICY)
    base = root/"data/runs"
    products = base/pid/"passability"
    features = load_json(products/"segment_event.geojson")["features"]
    a,b = features[0]["geometry"]["coordinates"]
    clocks = load_json(products/"summary.json")["frames"]
    first, terminal = clocks[0]["timestamp"], clocks[-1]["timestamp"]
    def calculate(label, start=a, end=b):
        return base/route_run(root, pid, label, start, end)
    first_output = calculate(first)
    result = load_json(first_output/"route/comparison.json")
    assert result["status"] == "no_flood_aware_route" and result["baseline"]["passability"] == "Unknown"
    assert result["passability_run_id"] == pid
    for label in (terminal, EVENT):
        reverse = load_json(calculate(label, b, a)/"route/comparison.json")
        assert reverse["baseline"]["passability"] == "Impassable"
        assert reverse["baseline"]["edge_ids"] == ["1_0_reverse"]
    assert output_hashes(first_output) == output_hashes(calculate(first))
    with pytest.raises(ValueError, match="unavailable passability frame"):
        calculate("missing")
    same = calculate(EVENT, a, a)
    assert load_json(same/"route/paths.geojson")["features"][0]["geometry"] == {"type":"Point","coordinates":a}
    graph = root/config["source_road_graph"]
    graph.write_text(graph.read_text()+"\n")
    with pytest.raises(ValueError, match="differs"):
        calculate(first)
