"""Apply a single Task 4.3 assessment to the existing P8 directed router."""
import csv
import math
from collections import Counter
from uuid import uuid4

from coupling_inputs import attested, load_json, upstream
from generate_inundation import write_json
from road_passability import STAGE, STATUSES, number
from route_flood_safe import DirectedRouter, load_graph
from run_manifest import checksum, simulation_run, validation_results


EVENT = "event_maximum"


def validate_policy(policy):
    if any(policy[k] not in ("exclude","penalize") for k in ("unknown_policy","restricted_policy")):
        raise ValueError("Unknown routing policy")
    for key, lower in (("unknown_cost_multiplier",1), ("restricted_penalty_factor",0)):
        x = policy[key]
        if type(x) not in (float,int) or not math.isfinite(x) or x <= lower:
            raise ValueError(f"Invalid routing cost parameter {key}")


def snapshot(features, series, timestamp, graph):
    static = {f["id"]: f["properties"] for f in features}
    if len(static) != len(features):
        raise ValueError("Duplicate physical segment identifier")
    if timestamp == EVENT:
        states = static
    else:
        states = {}
        with series.open(newline="", encoding="utf-8") as stream:
            for row in csv.DictReader(stream):
                if row["timestamp"] == timestamp:
                    sid = row["segment_id"]
                    if sid in states or sid not in static or row["road_id"] != static[sid]["road_id"]:
                        raise ValueError("Segment-frame identifier mismatch")
                    states[sid] = row
        if states.keys() != static.keys():
            raise ValueError(f"Incomplete or unavailable passability frame: {timestamp}")
    by_edge = {}
    for sid, props in static.items():
        state = states[sid]
        if state["passability"] not in STATUSES:
            raise ValueError("Invalid passability status")
        exposure = dict(segment_id=sid, road_id=props["road_id"], passability=state["passability"],
                        coverage=state["coverage"], criterion=state["criterion"],
                        max_depth_m=number(state["max_depth_m"]), known_wet_seconds=number(state["known_wet_seconds"]),
                        known_flooded_length_m=number(state["known_flooded_length_m"]),
                        known_flooded_proportion=number(state["known_flooded_proportion"]))
        for ref in props["directed_edges"]:
            eid = ref["edge_id"]
            edge = graph.edges.get(eid)
            if (eid in by_edge or edge is None or (edge.source,edge.target,edge.road_id) !=
                    (ref["source_node"],ref["target_node"],props["road_id"])):
                raise ValueError(f"Graph edge join mismatch for {eid}")
            by_edge[eid] = exposure
    if by_edge.keys() != graph.edges.keys():
        raise ValueError("Incomplete passability join to P8 graph")
    return by_edge


class PassabilityRouter(DirectedRouter):
    def __init__(self, config, study_area, graph, timestamp, by_edge, policy, impassable_depth_m):
        super().__init__(config, study_area, graph, (timestamp,))
        validate_policy(policy)
        self.by_edge = by_edge
        self.policy = policy
        self.depth_scale = impassable_depth_m

    def edge_cost(self, edge, timestamp, flood_aware):
        if not flood_aware:
            return edge.length_m
        state = self.by_edge[edge.edge_id]
        status = state["passability"]
        if status == "Impassable":
            return None
        if status == "Unknown":
            if self.policy["unknown_policy"] == "exclude":
                return None
            return edge.length_m * self.policy["unknown_cost_multiplier"]
        if status == "Restricted":
            if self.policy["restricted_policy"] == "exclude":
                return None
            exposure = max(state["max_depth_m"]/self.depth_scale, state["known_flooded_proportion"])
            return edge.length_m * (1 + self.policy["restricted_penalty_factor"] * exposure)
        return edge.length_m

    def _path_metrics(self, path, timestamp, flood_aware):
        segments = [dict(edge_id=eid, source_node=self.graph.edges[eid].source, target_node=self.graph.edges[eid].target,
                         length_m=self.graph.edges[eid].length_m, **self.by_edge[eid]) for eid in path or []]
        counts = Counter(s["passability"] for s in segments)
        depths = [s["max_depth_m"] for s in segments if s["max_depth_m"] is not None]
        lengths = [s["known_flooded_length_m"] for s in segments if s["known_flooded_length_m"] is not None]
        status = next((k for k in ("Impassable","Unknown","Restricted","Passable") if counts[k]), None)
        warnings = []
        if path is None:
            warnings.append("No eligible directed path." if flood_aware else "Destination is disconnected in the directed graph.")
        if counts["Unknown"]:
            warnings.append("The path includes segments with unknown passability.")
        if counts["Impassable"]:
            warnings.append("The baseline crosses segments assessed as impassable.")
        if counts["Restricted"]:
            warnings.append("The path includes segments assessed as restricted.")
        if any(s["coverage"] != "full" for s in segments):
            warnings.append("Exposure metrics cover only the modeled portions with valid data.")
        return dict(edge_ids=path or [], ordered_segments=segments, passability=status, warnings=warnings,
                    distance_m=math.fsum(s["length_m"] for s in segments) if path is not None else None,
                    route_cost=math.fsum(self.edge_cost(self.graph.edges[eid], timestamp, flood_aware)
                                         for eid in path) if path is not None else None,
                    maximum_depth_m=max(depths, default=None),
                    known_flooded_length_m=math.fsum(lengths) if lengths else None,
                    affected_segments=[s["edge_id"] for s in segments if (s["known_flooded_length_m"] or 0) > 0],
                    impassable_segments=[s["edge_id"] for s in segments if s["passability"] == "Impassable"],
                    unknown_segments=[s["edge_id"] for s in segments if s["passability"] == "Unknown"])


def route_run(root, run_id, timestamp, origin, destination, policy_path=None):
    folder, source = upstream(root, STAGE, run_id)
    policy_path = policy_path or root/"config/passability_routing.json"
    config_path = root/"config/routing.json"
    config = load_json(config_path)
    area_path, graph_path = root/config["study_area_config"], root/config["source_road_graph"]
    if (graph_path.relative_to(root).as_posix() != source["graph_input"]["path"]
            or checksum(graph_path) != source["graph_input"]["sha256"]):
        raise ValueError("P8 graph differs from the assessed network")
    base = folder/"passability"
    geometry = attested(root, source, base/"segment_event.geojson", "outputs")
    inputs = [folder/"manifest.json", geometry, graph_path]
    series = None
    if timestamp != EVENT:
        series = attested(root, source, base/"timeseries.csv", "outputs")
        inputs.append(series)
    for lon, lat in (origin, destination):
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("Invalid WGS84 route endpoint")
    run = str(uuid4())
    out = root/"data/runs"/run/"route"
    with simulation_run(root, "P8-passability-routing", inputs, [out], [config_path, area_path, policy_path],
                        run_id=run) as record:
        graph = load_graph(graph_path)
        states = snapshot(load_json(geometry)["features"], series, timestamp, graph)
        policy = load_json(policy_path)
        engine = PassabilityRouter(config, load_json(area_path), graph, timestamp, states, policy,
                                   source["criteria"]["impassable_depth_m"])
        result = engine.route(origin, destination, timestamp)
        lineage = {k:source[k] for k in ("impact_run_id","interface_run_id","p7_run_id","source_run_id","event_id","source_event")}
        metadata = dict(**lineage, passability_run_id=run_id, assessment_scope="event_envelope" if timestamp == EVENT else "frame",
                        interpretation="Provisional model-based flood-aware route", passability_criteria=source["criteria"],
                        impact_depth_threshold_m=source["impact_depth_threshold_m"], routing_policy=policy)
        result.update(metadata)
        geo = engine.to_geojson(result)
        geo["properties"].update(metadata)
        if result["snapped_origin"]["node_id"] == result["snapped_destination"]["node_id"]:
            point = graph.nodes[result["snapped_origin"]["node_id"]]
            for name in ("baseline","flood_aware"):
                geo["features"].append(dict(type="Feature", id=name, properties=dict(route_type=name,
                    distance_m=0., edge_ids=[], includes_snap_connectors=False),
                    geometry=dict(type="Point", coordinates=list(point))))
        for f in geo["features"]:
            metrics = result[f["id"]]
            f["properties"].update(passability=metrics["passability"], warnings=metrics["warnings"],
                                   segment_ids=[s["segment_id"] for s in metrics["ordered_segments"]])
        write_json(out/"comparison.json", result)
        write_json(out/"paths.geojson", geo)
        record.update(**metadata, timestamp=timestamp, origin=origin, destination=destination, route_status=result["status"])
        validation_results(record, dict(complete_directed_edge_join=True))
    return run
