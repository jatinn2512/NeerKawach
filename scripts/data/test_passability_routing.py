from dataclasses import replace
from pathlib import Path
import sys

import pytest
from rasterio.warp import transform

import generate_inundation as p7
import road_flood_impact as impact_mod
import road_flood_interface as spatial_mod
import road_passability as passability_mod
from coupling_inputs import load_json
from passability_routing import EVENT, PassabilityRouter, route_run, validate_policy
from route_flood_safe import Edge, RoadGraph, haversine_m, load_graph, polyline_length_m
from test_road_flood_interface import event, save
from test_road_passability import assessment, network, output_hashes
from verify_passability_routing import verify

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acquire_osm_roads import build_geojson, graphml


ROOT = Path(__file__).resolve().parents[2]
POLICY = load_json(ROOT/"config/passability_routing.json")
PASS_CFG = load_json(ROOT/"config/road_passability.json")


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
    impassable_stays_blocked = route(diamond("Impassable","Impassable", unknown_policy="penalize", restricted_policy="penalize"))
    assert impassable_stays_blocked["status"] == "no_flood_aware_route"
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


def test_restricted_penalty_depth_vs_proportion_and_tradeoff():
    # Depth-driven (0.24 / 0.30 = 0.8 > 0.10) vs proportion-driven (0.50 > 0.06 / 0.30 = 0.2).
    nodes = {"A": (77.0, 13.0), "B": (77.001, 13.0), "C": (77.0005, 13.0008)}
    line_ab = (nodes["A"], nodes["B"])
    len_ab = haversine_m(*line_ab)
    line_ac = (nodes["A"], nodes["C"])
    line_cb = (nodes["C"], nodes["B"])
    detour_len = haversine_m(*line_ac) + haversine_m(*line_cb)

    def make_router(depth, proportion, penalty=10.0):
        edges = {
            "1_0": Edge("1_0", "A", "B", "1", "way/1", "residential", "", "yes", "", line_ab, len_ab),
            "2_0": Edge("2_0", "A", "C", "2", "way/2", "residential", "", "yes", "", line_ac, haversine_m(*line_ac)),
            "2_1": Edge("2_1", "C", "B", "2", "way/2", "residential", "", "yes", "", line_cb, haversine_m(*line_cb)),
        }
        outgoing = {"A": ["1_0", "2_0"], "B": [], "C": ["2_1"]}
        states = {
            "1_0": dict(segment_id="1_0", road_id="way/1", passability="Restricted", coverage="full",
                        max_depth_m=depth, known_flooded_proportion=proportion,
                        known_flooded_length_m=proportion * len_ab),
            "2_0": dict(segment_id="2_0", road_id="way/2", passability="Passable", coverage="full",
                        max_depth_m=0.0, known_flooded_proportion=0.0, known_flooded_length_m=0.0),
            "2_1": dict(segment_id="2_1", road_id="way/2", passability="Passable", coverage="full",
                        max_depth_m=0.0, known_flooded_proportion=0.0, known_flooded_length_m=0.0),
        }
        graph = RoadGraph(nodes, edges, outgoing, Path("fixture.graphml"))
        return PassabilityRouter({"snap_tolerance_m": 10}, {}, graph, "frame", states,
                                 dict(POLICY, restricted_penalty_factor=penalty), 0.3)

    # High penalty -> detour is cheaper than penalized Restricted direct edge (1 + 10*0.8 = 9x).
    detour_res = make_router(0.24, 0.10, penalty=10.0).route(nodes["A"], nodes["B"], "frame")
    assert detour_res["flood_aware"]["edge_ids"] == ["2_0", "2_1"]
    assert detour_res["flood_aware"]["distance_m"] == pytest.approx(detour_len)

    # Low penalty -> Restricted shortcut cost (1 + 0.5*0.5 = 1.25x) < detour_len (~1.96x).
    direct_prop = make_router(0.06, 0.50, penalty=0.5).route(nodes["A"], nodes["B"], "frame")
    assert direct_prop["flood_aware"]["edge_ids"] == ["1_0"]
    assert direct_prop["flood_aware"]["route_cost"] == pytest.approx(len_ab * (1.0 + 0.5 * 0.50))

    # Depth-driven check when restricted edge is taken: exposure = max(0.24/0.30, 0.10) = 0.80.
    direct_depth = make_router(0.24, 0.10, penalty=0.5).route(nodes["A"], nodes["B"], "frame")
    assert direct_depth["flood_aware"]["edge_ids"] == ["1_0"]
    assert direct_depth["flood_aware"]["route_cost"] == pytest.approx(len_ab * (1.0 + 0.5 * 0.80))


@pytest.fixture
def corridor_assessment(event):
    root, _, p6 = event
    p7_run = p7.run(p6)["run_id"]
    # Grid origin=(788000, 1431700), 30m cells:
    # (1,0) dx[0,30) dy[-60,-30) -> Impassable 0.5m; (1,1)/(1,2) -> dry 0.0m; (0,2) -> NoData.
    coords = {
        100: (35, -45), 101: (15, -45), 102: (45, -35),
        103: (75, -45), 104: (75, -15), 105: (70, -50), 106: (80, -50),
    }
    raw_ways = [
        (1, "yes", [100, 101, 102]),  # Shortcut through Impassable (1,0), one-way 100->102
        (2, "-1", [102, 103, 100]),   # Reversed one-way detour 100->103->102 through dry cells
        (3, "", [102, 104]),          # Partial coverage into NoData (0,2) -> Unknown
        (4, "", [105, 106]),          # Disconnected component
    ]
    ways = []
    for wid, oneway, nids in raw_ways:
        x, y = zip(*(coords[n] for n in nids))
        lon, lat = transform(32643, 4326, [788000 + v for v in x], [1431700 + v for v in y])
        tags = {"highway": "residential"}
        if oneway:
            tags["oneway"] = oneway
        ways.append(dict(id=wid, nodes=nids, tags=tags,
                         geometry=[dict(lon=a, lat=b) for a, b in zip(lon, lat)]))
    bbox = (-90, -180, 90, 180)
    roads = save(root / "roads/roads.geojson", build_geojson(ways, bbox))
    roads.with_suffix(".graphml").write_text(graphml(ways, bbox), encoding="utf-8")
    save(roads.with_name("metadata.json"), dict(crs="EPSG:4326", source="synthetic corridor"))
    save(root / "config/routing.json", dict(
        study_area_config="config/study_area.json",
        source_road_graph="roads/roads.graphml",
        source_road_geojson="roads/roads.geojson",
        snap_tolerance_m=2.0,
        provenance=dict(road_graph_crs="EPSG:4326"),
    ))
    save(root / "config/road_passability.json", PASS_CFG)
    save(root / "config/passability_routing.json", POLICY)
    iid = impact_mod.assess(root, spatial_mod.integrate(root, p7_run))
    pid = passability_mod.assess(root, iid)
    return root, pid, ways


def test_end_to_end_detour_oneway_unknown_disconnected_and_replay(corridor_assessment):
    root, pid, ways = corridor_assessment
    a = (ways[0]["geometry"][0]["lon"], ways[0]["geometry"][0]["lat"])
    b = (ways[0]["geometry"][-1]["lon"], ways[0]["geometry"][-1]["lat"])
    partial_end = (ways[2]["geometry"][-1]["lon"], ways[2]["geometry"][-1]["lat"])
    island = (ways[3]["geometry"][0]["lon"], ways[3]["geometry"][0]["lat"])
    clocks = load_json(root / "data/runs" / pid / "passability/summary.json")["frames"]
    frame1 = clocks[1]["timestamp"]

    # 1. Alternative detour avoiding Impassable shortcut + oneway="-1" forward + geometry + verify + replay
    run1 = route_run(root, pid, EVENT, a, b)
    run2 = route_run(root, pid, EVENT, a, b)
    assert output_hashes(root / "data/runs" / run1) == output_hashes(root / "data/runs" / run2)
    summary = verify(root, run1)
    assert summary["status"] == "ok"
    comp = load_json(root / "data/runs" / run1 / "route/comparison.json")
    assert comp["baseline"]["edge_ids"] == ["1_0", "1_1"]
    assert comp["baseline"]["passability"] == "Impassable"
    assert comp["flood_aware"]["edge_ids"] == ["2_1", "2_0"]
    assert comp["flood_aware"]["passability"] == "Passable"
    assert comp["flood_aware"]["distance_m"] > comp["baseline"]["distance_m"]

    # Frame 1 deterministic replay & verification
    fr_a = route_run(root, pid, frame1, a, b)
    fr_b = route_run(root, pid, frame1, a, b)
    assert output_hashes(root / "data/runs" / fr_a) == output_hashes(root / "data/runs" / fr_b)
    assert verify(root, fr_a)["status"] == "ok"

    # 2. One-way constraint forbids reverse B -> A (no_route)
    rev_run = route_run(root, pid, EVENT, b, a)
    assert verify(root, rev_run)["status"] == "no_route"
    rev_geo = load_json(root / "data/runs" / rev_run / "route/paths.geojson")
    assert rev_geo["features"] == []

    # 3. Disconnected destination (A -> Island)
    disc_run = route_run(root, pid, EVENT, a, island)
    assert verify(root, disc_run)["status"] == "no_route"

    # 4. Partial-coverage Unknown: excluded by default -> no_flood_aware_route
    unk_excl = route_run(root, pid, EVENT, a, partial_end)
    assert verify(root, unk_excl)["status"] == "no_flood_aware_route"
    unk_geo = load_json(root / "data/runs" / unk_excl / "route/paths.geojson")
    assert [f["id"] for f in unk_geo["features"]] == ["baseline"]

    # 5. Partial-coverage Unknown: explicit penalize policy retains Unknown status & warnings
    penalize_policy = save(root / "config/penalize_unknown.json", dict(POLICY, unknown_policy="penalize"))
    unk_pen = route_run(root, pid, EVENT, a, partial_end, penalize_policy)
    pen_summary = verify(root, unk_pen)
    assert pen_summary["status"] == "ok"
    assert pen_summary["flood_aware"]["passability"] == "Unknown"
    assert pen_summary["flood_aware"]["unknown_segments_count"] == 1
    assert pen_summary["flood_aware"]["incomplete_coverage_count"] == 1
    pen_comp = load_json(root / "data/runs" / unk_pen / "route/comparison.json")
    assert any("unknown passability" in w for w in pen_comp["flood_aware"]["warnings"])
    assert any("modeled portions with valid data" in w for w in pen_comp["flood_aware"]["warnings"])
    unk_seg = pen_comp["flood_aware"]["ordered_segments"][-1]
    assert pen_comp["flood_aware"]["route_cost"] == pytest.approx(
        pen_comp["flood_aware"]["distance_m"] + 10.0 * unk_seg["length_m"])
    # Still avoids Impassable shortcut 1_0->1_1 even when unknown_policy="penalize"
    assert pen_comp["flood_aware"]["edge_ids"] == ["2_1", "2_0", "3_0"]

    # 6. Restricted exclusion policy override via route_run(..., policy_path=...)
    excl_policy = save(root / "config/exclude_restricted.json", dict(POLICY, restricted_policy="exclude"))
    assert verify(root, route_run(root, pid, EVENT, a, b, excl_policy))["status"] == "ok"

    # 7. Tampering comparison.json must fail verify()
    comp_path = root / "data/runs" / run1 / "route/comparison.json"
    tampered = load_json(comp_path)
    tampered["flood_aware"]["distance_m"] += 5.0
    save(comp_path, tampered)
    with pytest.raises(ValueError, match="Checksum mismatch"):
        verify(root, run1)


def test_bellandur_graph_oneway_and_detour():
    graph = load_graph(ROOT / "data/roads/processed/bellandur_roads.graphml")
    states = {
        eid: dict(segment_id=eid.removesuffix("_reverse"), road_id=edge.road_id, passability="Passable",
                  coverage="full", criterion="full_coverage_below_criteria", max_depth_m=0.0,
                  known_wet_seconds=0.0, known_flooded_length_m=0.0, known_flooded_proportion=0.0)
        for eid, edge in graph.edges.items()
    }
    # Force a detour on the P8 OD corridor by marking two baseline shortcut edges Impassable
    for blocked in ("1212554496_5", "1212554496_6"):
        states[blocked].update(passability="Impassable", max_depth_m=0.45, known_flooded_proportion=1.0,
                               known_flooded_length_m=graph.edges[blocked].length_m)
    engine = PassabilityRouter({"snap_tolerance_m": 500.0}, {}, graph, "frame", states, POLICY, 0.3)

    # One-way forward vs reverse no_route on 1306637874_0
    e_ow = graph.edges["1306637874_0"]
    assert e_ow.oneway == "yes" and "1306637874_0_reverse" not in graph.edges
    assert engine.route(graph.nodes[e_ow.source], graph.nodes[e_ow.target], "frame")["status"] == "ok"
    assert engine.route(graph.nodes[e_ow.target], graph.nodes[e_ow.source], "frame")["status"] == "no_route"

    # Reverse of one-way 24328466_0..2 must take legal directed detour (cannot reverse 24328466_*)
    loop = engine.route(graph.nodes["11234065370"], graph.nodes["263870522"], "frame")
    assert loop["status"] == "ok"
    assert all(not eid.startswith("24328466_") for eid in loop["baseline"]["edge_ids"])
    assert loop["baseline"]["distance_m"] > 200.0

    # P8 corridor avoids blocked Impassable edges on real Bellandur graph
    res = engine.route((77.6644403, 12.9251483), (77.6572335, 12.9407548), "frame")
    assert res["status"] == "ok"
    assert res["baseline"]["passability"] == "Impassable"
    assert res["flood_aware"]["passability"] == "Passable"
    assert res["flood_aware"]["impassable_segments"] == []
    line = engine.to_geojson(res)["features"][1]["geometry"]["coordinates"]
    assert polyline_length_m([tuple(p) for p in line]) == pytest.approx(res["flood_aware"]["distance_m"])
