"""Independently verify published Task 4.4 route runs against graph, passability, geometry, and policy rules."""

from __future__ import annotations

import argparse
from collections import Counter, deque
import heapq
import json
import math
from pathlib import Path
from typing import Any

from coupling_inputs import attested, load_json, upstream
from passability_routing import EVENT, PassabilityRouter, snapshot, validate_policy
from route_flood_safe import ENDPOINT_TOLERANCE_M, haversine_m, load_graph, polyline_length_m
from run_manifest import checksum


ROOT = Path(__file__).resolve().parents[2]
ROUTE_STATUSES = ("ok", "no_route", "no_flood_aware_route")


def _independent_cost(edge_length_m: float, state: dict[str, Any], policy: dict[str, Any],
                      impassable_depth_m: float, flood_aware: bool) -> float | None:
    if not flood_aware:
        return edge_length_m
    status = state["passability"]
    if status == "Impassable":
        return None
    if status == "Unknown":
        if policy["unknown_policy"] == "exclude":
            return None
        return edge_length_m * float(policy["unknown_cost_multiplier"])
    if status == "Restricted":
        if policy["restricted_policy"] == "exclude":
            return None
        exposure = max(float(state["max_depth_m"]) / impassable_depth_m, float(state["known_flooded_proportion"]))
        return edge_length_m * (1.0 + float(policy["restricted_penalty_factor"]) * exposure)
    return edge_length_m


def _is_reachable(graph: Any, source: str, target: str, states: dict[str, dict[str, Any]],
                  policy: dict[str, Any], impassable_depth_m: float, flood_aware: bool) -> bool:
    if source == target:
        return True
    seen = {source}
    queue = deque([source])
    while queue:
        node = queue.popleft()
        for eid in graph.outgoing.get(node, []):
            edge = graph.edges[eid]
            if _independent_cost(edge.length_m, states[eid], policy, impassable_depth_m, flood_aware) is None:
                continue
            if edge.target == target:
                return True
            if edge.target not in seen:
                seen.add(edge.target)
                queue.append(edge.target)
    return False


def _independent_min_cost(graph: Any, source: str, target: str, states: dict[str, dict[str, Any]],
                          policy: dict[str, Any], impassable_depth_m: float, flood_aware: bool) -> float | None:
    if source == target:
        return 0.0
    dist: dict[str, float] = {source: 0.0}
    heap: list[tuple[float, str]] = [(0.0, source)]
    while heap:
        cost, node = heapq.heappop(heap)
        if cost > dist.get(node, math.inf) + 1e-12:
            continue
        if node == target:
            return cost
        for eid in graph.outgoing.get(node, []):
            edge = graph.edges[eid]
            step = _independent_cost(edge.length_m, states[eid], policy, impassable_depth_m, flood_aware)
            if step is None:
                continue
            cand = cost + step
            if cand < dist.get(edge.target, math.inf) - 1e-12:
                dist[edge.target] = cand
                heapq.heappush(heap, (cand, edge.target))
    return None


def _reconstruct_coordinates(graph: Any, edge_ids: list[str]) -> list[list[float]]:
    coords: list[list[float]] = []
    for index, eid in enumerate(edge_ids):
        edge = graph.edges[eid]
        points = edge.geometry if index == 0 else edge.geometry[1:]
        for pt in points:
            item = [float(pt[0]), float(pt[1])]
            if not coords or coords[-1] != item:
                coords.append(item)
    return coords


def _exposure_breakdown(ordered_segments: list[dict[str, Any]]) -> dict[str, Any]:
    restricted = [s for s in ordered_segments if s["passability"] == "Restricted"]
    impassable = [s for s in ordered_segments if s["passability"] == "Impassable"]
    unknown = [s for s in ordered_segments if s["passability"] == "Unknown"]
    incomplete = [s for s in ordered_segments if s["coverage"] != "full"]
    return {
        "restricted_segments_count": len(restricted),
        "restricted_length_m": math.fsum(s["length_m"] for s in restricted),
        "impassable_segments_count": len(impassable),
        "impassable_length_m": math.fsum(s["length_m"] for s in impassable),
        "unknown_segments_count": len(unknown),
        "unknown_length_m": math.fsum(s["length_m"] for s in unknown),
        "incomplete_coverage_count": len(incomplete),
        "incomplete_coverage_length_m": math.fsum(s["length_m"] for s in incomplete),
    }


def _verify_route_branch(name: str, route_data: dict[str, Any], feature: dict[str, Any] | None,
                         graph: Any, states: dict[str, dict[str, Any]], policy: dict[str, Any],
                         impassable_depth_m: float, origin_node: str, destination_node: str,
                         active: bool) -> None:
    flood_aware = name == "flood_aware"
    edge_ids: list[str] = route_data["edge_ids"]
    ordered: list[dict[str, Any]] = route_data["ordered_segments"]
    if not active:
        if edge_ids or ordered or route_data["distance_m"] is not None or route_data["route_cost"] is not None:
            raise ValueError(f"Inactive {name} branch must not report path metrics")
        if feature is not None:
            raise ValueError(f"Inactive {name} branch must not emit a GeoJSON feature")
        if not route_data["warnings"]:
            raise ValueError(f"Inactive {name} branch missing explicit warning")
        return

    if len(edge_ids) != len(ordered):
        raise ValueError(f"{name} edge_ids and ordered_segments length mismatch")
    if feature is None:
        raise ValueError(f"Active {name} branch missing GeoJSON feature")

    if origin_node == destination_node:
        if edge_ids or ordered or route_data["distance_m"] != 0.0 or route_data["route_cost"] != 0.0:
            raise ValueError(f"Same-node {name} route must have zero distance and empty edges")
        if feature["geometry"] != {"type": "Point", "coordinates": list(graph.nodes[origin_node])}:
            raise ValueError(f"Same-node {name} geometry mismatch")
        if feature["properties"]["edge_ids"] or feature["properties"]["segment_ids"]:
            raise ValueError(f"Same-node {name} feature properties must have empty edge/segment IDs")
        return

    if not edge_ids:
        raise ValueError(f"Active {name} route between distinct nodes cannot have empty edge_ids")

    first_edge = graph.edges[edge_ids[0]]
    last_edge = graph.edges[edge_ids[-1]]
    if first_edge.source != origin_node or last_edge.target != destination_node:
        raise ValueError(f"{name} route endpoints ({first_edge.source}, {last_edge.target}) != ({origin_node}, {destination_node})")

    prev_target: str | None = None
    total_dist = 0.0
    total_cost = 0.0
    depths: list[float] = []
    flood_lengths: list[float] = []
    expected_affected: list[str] = []
    expected_impassable: list[str] = []
    expected_unknown: list[str] = []

    for eid, seg in zip(edge_ids, ordered, strict=True):
        if eid not in graph.edges:
            raise ValueError(f"{name} references unknown graph edge {eid}")
        edge = graph.edges[eid]
        if edge.geometry_issue:
            raise ValueError(f"{name} edge {eid} has geometry issue: {edge.geometry_issue}")
        if eid not in graph.outgoing.get(edge.source, []):
            raise ValueError(f"{name} edge {eid} missing from directed outgoing adjacency")
        if prev_target is not None and edge.source != prev_target:
            raise ValueError(f"{name} path disconnected at {eid}: {prev_target} -> {edge.source}")
        prev_target = edge.target

        if edge.oneway.lower() in ("yes", "true", "1", "-1") and f"{seg['segment_id']}_reverse" in graph.edges:
            raise ValueError(f"One-way edge {eid} unexpectedly has reverse edge in graph")

        state = states[eid]
        for field in ("segment_id", "road_id", "passability", "coverage", "criterion",
                      "max_depth_m", "known_wet_seconds", "known_flooded_length_m", "known_flooded_proportion"):
            if seg[field] != state[field]:
                raise ValueError(f"{name} segment {eid} field {field} disagrees with Task 4.3 state")
        if (seg["edge_id"], seg["source_node"], seg["target_node"]) != (eid, edge.source, edge.target):
            raise ValueError(f"{name} segment {eid} topology disagrees with GraphML")
        if not math.isclose(seg["length_m"], edge.length_m, rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError(f"{name} segment {eid} length disagrees with GraphML")

        if flood_aware:
            if state["passability"] == "Impassable":
                raise ValueError(f"Flood-aware route traversed Impassable edge {eid}")
            if state["passability"] == "Unknown" and policy["unknown_policy"] == "exclude":
                raise ValueError(f"Flood-aware route traversed excluded Unknown edge {eid}")
            if state["passability"] == "Restricted" and policy["restricted_policy"] == "exclude":
                raise ValueError(f"Flood-aware route traversed excluded Restricted edge {eid}")

        geom_len = polyline_length_m(list(edge.geometry))
        if not math.isclose(geom_len, edge.length_m, rel_tol=1e-9, abs_tol=1e-6):
            raise ValueError(f"Edge {eid} geometry length {geom_len} disagrees with edge.length_m {edge.length_m}")
        total_dist += geom_len

        step_cost = _independent_cost(edge.length_m, state, policy, impassable_depth_m, flood_aware)
        if step_cost is None:
            raise ValueError(f"{name} traversed ineligible edge {eid}")
        total_cost += step_cost

        if state["max_depth_m"] is not None:
            depths.append(state["max_depth_m"])
        if state["known_flooded_length_m"] is not None:
            flood_lengths.append(state["known_flooded_length_m"])
        if (state["known_flooded_length_m"] or 0.0) > 0.0:
            expected_affected.append(eid)
        if state["passability"] == "Impassable":
            expected_impassable.append(eid)
        if state["passability"] == "Unknown":
            expected_unknown.append(eid)

    if not math.isclose(route_data["distance_m"], total_dist, rel_tol=1e-9, abs_tol=1e-6):
        raise ValueError(f"{name} distance_m {route_data['distance_m']} disagrees with independent sum {total_dist}")
    if not math.isclose(route_data["route_cost"], total_cost, rel_tol=1e-9, abs_tol=1e-6):
        raise ValueError(f"{name} route_cost {route_data['route_cost']} disagrees with independent sum {total_cost}")

    optimal = _independent_min_cost(graph, origin_node, destination_node, states, policy, impassable_depth_m, flood_aware)
    if optimal is None or route_data["route_cost"] > optimal + 1e-6:
        raise ValueError(f"{name} route_cost {route_data['route_cost']} is suboptimal vs independent Dijkstra {optimal}")

    counts = Counter(s["passability"] for s in ordered)
    expected_status = next((k for k in ("Impassable", "Unknown", "Restricted", "Passable") if counts[k]), None)
    if route_data["passability"] != expected_status:
        raise ValueError(f"{name} passability {route_data['passability']} != {expected_status}")
    if route_data["affected_segments"] != expected_affected:
        raise ValueError(f"{name} affected_segments mismatch")
    if route_data["impassable_segments"] != expected_impassable:
        raise ValueError(f"{name} impassable_segments mismatch")
    if route_data["unknown_segments"] != expected_unknown:
        raise ValueError(f"{name} unknown_segments mismatch")
    expected_max_d = max(depths, default=None)
    if route_data["maximum_depth_m"] != expected_max_d:
        raise ValueError(f"{name} maximum_depth_m {route_data['maximum_depth_m']} != {expected_max_d}")
    expected_fl = math.fsum(flood_lengths) if flood_lengths else None
    if (route_data["known_flooded_length_m"] is None) != (expected_fl is None) or (
            expected_fl is not None and not math.isclose(route_data["known_flooded_length_m"], expected_fl, rel_tol=1e-12, abs_tol=1e-9)):
        raise ValueError(f"{name} known_flooded_length_m mismatch")

    props = feature["properties"]
    if props["edge_ids"] != edge_ids or props["segment_ids"] != [s["segment_id"] for s in ordered]:
        raise ValueError(f"{name} GeoJSON feature edge/segment IDs disagree with comparison JSON")
    if props["includes_snap_connectors"] is not False:
        raise ValueError(f"{name} GeoJSON includes_snap_connectors must be False")
    if not math.isclose(props["distance_m"], route_data["distance_m"], rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError(f"{name} GeoJSON distance_m disagrees with comparison JSON")
    geom = feature["geometry"]
    if not geom or geom.get("type") != "LineString":
        raise ValueError(f"{name} GeoJSON geometry must be LineString")
    coords = geom["coordinates"]
    expected_coords = _reconstruct_coordinates(graph, edge_ids)
    if coords != expected_coords:
        raise ValueError(f"{name} GeoJSON coordinates disagree with ordered edge geometries")
    if haversine_m(tuple(coords[0]), graph.nodes[origin_node]) > ENDPOINT_TOLERANCE_M:
        raise ValueError(f"{name} GeoJSON start coordinate misses snapped origin node")
    if haversine_m(tuple(coords[-1]), graph.nodes[destination_node]) > ENDPOINT_TOLERANCE_M:
        raise ValueError(f"{name} GeoJSON end coordinate misses snapped destination node")
    line_dist = polyline_length_m([tuple(c) for c in coords])
    if not math.isclose(line_dist, route_data["distance_m"], rel_tol=1e-9, abs_tol=1e-6):
        raise ValueError(f"{name} GeoJSON polyline length {line_dist} disagrees with distance_m {route_data['distance_m']}")


def verify(root: Path, run_id: str) -> dict[str, Any]:
    """Verify one published P8-passability-routing run and return comparison summary metrics."""
    folder, manifest = upstream(root, "P8-passability-routing", run_id)
    for item in manifest["inputs"] + manifest["outputs"]:
        if checksum(root / item["path"]) != item["sha256"]:
            raise ValueError(f"Checksum mismatch for route artifact {item['path']}")

    pass_id = manifest["passability_run_id"]
    pass_folder, pass_manifest = upstream(root, "road-passability", pass_id)
    for item in pass_manifest["inputs"] + pass_manifest["outputs"]:
        if checksum(root / item["path"]) != item["sha256"]:
            raise ValueError(f"Checksum mismatch for passability artifact {item['path']}")

    comp_path = attested(root, manifest, folder / "route/comparison.json", "outputs")
    geo_path = attested(root, manifest, folder / "route/paths.geojson", "outputs")
    comparison = load_json(comp_path)
    geojson = load_json(geo_path)

    routing_cfg = manifest["configuration"]["routing"]
    study_area = manifest["configuration"]["study_area"]
    policy = manifest["routing_policy"]
    validate_policy(policy)

    graph_path = root / routing_cfg["source_road_graph"]
    if (graph_path.relative_to(root).as_posix() != pass_manifest["graph_input"]["path"]
            or checksum(graph_path) != pass_manifest["graph_input"]["sha256"]):
        raise ValueError("Route graph differs from passability graph input")
    graph = load_graph(graph_path)

    seg_path = attested(root, pass_manifest, pass_folder / "passability/segment_event.geojson", "outputs")
    features = load_json(seg_path)["features"]
    timestamp = comparison["timestamp"]
    if timestamp != manifest["timestamp"]:
        raise ValueError("Comparison and manifest timestamps disagree")
    series = None if timestamp == EVENT else attested(root, pass_manifest, pass_folder / "passability/timeseries.csv", "outputs")
    states = snapshot(features, series, timestamp, graph)

    for eid, state in states.items():
        if state["coverage"] != "full" and state["passability"] not in ("Unknown", "Impassable"):
            raise ValueError(f"Incomplete-coverage edge {eid} silently classified as {state['passability']}")

    origin = (float(comparison["origin"]["longitude"]), float(comparison["origin"]["latitude"]))
    destination = (float(comparison["destination"]["longitude"]), float(comparison["destination"]["latitude"]))
    if list(origin) != manifest["origin"] or list(destination) != manifest["destination"]:
        raise ValueError("Comparison and manifest origin/destination disagree")

    nearest_orig = min(graph.nodes, key=lambda nid: (haversine_m(origin, graph.nodes[nid]), nid))
    nearest_dest = min(graph.nodes, key=lambda nid: (haversine_m(destination, graph.nodes[nid]), nid))
    orig_snap_m = haversine_m(origin, graph.nodes[nearest_orig])
    dest_snap_m = haversine_m(destination, graph.nodes[nearest_dest])
    snap_limit = float(routing_cfg["snap_tolerance_m"])
    if orig_snap_m > snap_limit or dest_snap_m > snap_limit:
        raise ValueError("Snapped distance exceeds configured snap tolerance")
    if comparison["snapped_origin"]["node_id"] != nearest_orig or not math.isclose(
            comparison["snapped_origin"]["distance_m"], orig_snap_m, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("Snapped origin disagrees with independent nearest-node calculation")
    if comparison["snapped_destination"]["node_id"] != nearest_dest or not math.isclose(
            comparison["snapped_destination"]["distance_m"], dest_snap_m, rel_tol=1e-12, abs_tol=1e-9):
        raise ValueError("Snapped destination disagrees with independent nearest-node calculation")

    status = comparison["status"]
    if status not in ROUTE_STATUSES or status != manifest["route_status"]:
        raise ValueError(f"Invalid or inconsistent route status: {status}")

    impassable_depth_m = float(pass_manifest["criteria"]["impassable_depth_m"])
    base_reachable = _is_reachable(graph, nearest_orig, nearest_dest, states, policy, impassable_depth_m, False)
    flood_reachable = _is_reachable(graph, nearest_orig, nearest_dest, states, policy, impassable_depth_m, True)
    expected_status = "no_route" if not base_reachable else "no_flood_aware_route" if not flood_reachable else "ok"
    if status != expected_status:
        raise ValueError(f"Route status {status} disagrees with graph reachability {expected_status}")

    features_by_id = {f["id"]: f for f in geojson["features"]}
    if len(features_by_id) != len(geojson["features"]):
        raise ValueError("Duplicate GeoJSON feature IDs")
    _verify_route_branch("baseline", comparison["baseline"], features_by_id.get("baseline"),
                         graph, states, policy, impassable_depth_m, nearest_orig, nearest_dest,
                         active=status != "no_route")
    _verify_route_branch("flood_aware", comparison["flood_aware"], features_by_id.get("flood_aware"),
                         graph, states, policy, impassable_depth_m, nearest_orig, nearest_dest,
                         active=status == "ok")

    expected_avoided = sorted(set(comparison["baseline"]["affected_segments"]) - set(comparison["flood_aware"]["edge_ids"]))
    if comparison["avoided_flooded_segments"] != expected_avoided:
        raise ValueError("avoided_flooded_segments mismatch")

    # Deterministic in-memory replay of PassabilityRouter.
    engine = PassabilityRouter(routing_cfg, study_area, graph, timestamp, states, policy, impassable_depth_m)
    replay = engine.route(origin, destination, timestamp)
    for key in ("status", "timestamp", "origin", "destination", "snapped_origin", "snapped_destination",
                "baseline", "flood_aware", "avoided_flooded_segments", "source_phase"):
        if comparison[key] != replay[key]:
            raise ValueError(f"Deterministic replay disagrees on {key}")

    def summarize(branch: dict[str, Any]) -> dict[str, Any]:
        breakdown = _exposure_breakdown(branch["ordered_segments"])
        return {
            "passability": branch["passability"],
            "edge_count": len(branch["edge_ids"]),
            "distance_m": branch["distance_m"],
            "route_cost": branch["route_cost"],
            "known_flooded_length_m": branch["known_flooded_length_m"],
            "maximum_depth_m": branch["maximum_depth_m"],
            "affected_segments_count": len(branch["affected_segments"]),
            **breakdown,
        }

    src_event = manifest["source_event"]
    return {
        "run_id": run_id,
        "passability_run_id": pass_id,
        "timestamp": timestamp,
        "assessment_scope": manifest["assessment_scope"],
        "source_phase": src_event.get("source_phase"),
        "historical": src_event.get("historical"),
        "mapping_mode": src_event.get("mapping_mode"),
        "status": status,
        "snapped_origin": comparison["snapped_origin"],
        "snapped_destination": comparison["snapped_destination"],
        "avoided_flooded_segments_count": len(comparison["avoided_flooded_segments"]),
        "baseline": summarize(comparison["baseline"]),
        "flood_aware": summarize(comparison["flood_aware"]),
        "verified": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", help="P8-passability-routing run UUID(s)")
    args = parser.parse_args()
    print(json.dumps([verify(ROOT, run_id) for run_id in args.runs], indent=2))


if __name__ == "__main__":
    main()
