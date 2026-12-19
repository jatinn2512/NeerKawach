"""Classify Task 4.2 segment exposure under a provisional assessment policy."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
from uuid import uuid4

from coupling_inputs import attested, load_json, upstream
from generate_inundation import write_json
from run_manifest import checksum, simulation_run, validation_results


ROOT = Path(__file__).resolve().parents[2]
STAGE = "road-passability"
STATUSES = ("Passable", "Restricted", "Impassable", "Unknown")


def number(value):
    if value in (None, ""):
        return None
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise ValueError("Exposure and policy values must be finite and nonnegative")
    return result


def validate_policy(policy):
    keys = ("restricted_depth_m", "impassable_depth_m", "impassable_min_affected_proportion",
            "impassable_min_known_wet_seconds")
    if any(type(policy[k]) not in (int, float) or number(policy[k]) is None for k in keys):
        raise ValueError("Invalid passability criteria")
    if not 0 < policy[keys[0]] < policy[keys[1]] or policy[keys[2]] > 1:
        raise ValueError("Invalid passability thresholds")


def classify(coverage, depth, fraction, wet_seconds, policy):
    if coverage not in ("full", "partial", "out_of_domain", "nodata", "unknown"):
        raise ValueError("Invalid segment coverage")
    if fraction is not None and fraction > 1:
        raise ValueError("Affected proportion exceeds one")
    if coverage not in ("full", "partial") or depth is None or fraction is None:
        return "Unknown", "missing_exposure"
    minimum_time = policy["impassable_min_known_wet_seconds"]
    if depth >= policy["impassable_depth_m"] and fraction >= policy["impassable_min_affected_proportion"]:
        if minimum_time and wet_seconds is None:
            return "Unknown", "missing_duration"
        if not minimum_time or wet_seconds >= minimum_time:
            return "Impassable", "impassable_criteria_met"
    if coverage != "full":
        return "Unknown", "incomplete_coverage"
    if depth >= policy["restricted_depth_m"]:
        return "Restricted", "restricted_depth"
    if fraction > 0:
        return "Restricted", "positive_affected_length"
    return "Passable", "full_coverage_below_criteria"


def decision(row, timestamp, wet_seconds, policy, provenance):
    depth = number(row["max_depth_m"])
    fraction = number(row["known_flooded_proportion"])
    affected = number(row["known_flooded_length_m"])
    status, reason = classify(row["coverage"], depth, fraction, wet_seconds, policy)
    if row["flood_status"] == "unknown" or affected is None:
        status, reason = "Unknown", "missing_exposure"
    return dict(**provenance, timestamp=timestamp, coverage=row["coverage"], max_depth_m=depth,
                known_flooded_proportion=fraction, known_flooded_length_m=affected,
                known_wet_seconds=wet_seconds, passability=status, criterion=reason)


def statistics(counts, lengths):
    return {s:dict(segments=counts[s], physical_length_m=lengths[s]) for s in STATUSES}


def publish(out, geometry, series, summary, policy, provenance):
    collection = load_json(geometry)
    features = {f["id"]:f for f in collection["features"]}
    if len(features) != len(collection["features"]) or len(features) != summary["segment_count"] or not features:
        raise ValueError("Invalid physical segment inventory")
    clocks = summary["frames"]
    if not clocks or len(clocks) != summary["frame_count"]:
        raise ValueError("Incomplete assessment clock")
    durations = Counter()
    frame_stats = []
    out.mkdir()
    with series.open(newline="", encoding="utf-8") as src, (out/"timeseries.csv").open("w", newline="", encoding="utf-8") as dst:
        reader = csv.DictReader(src)
        writer = None
        for clock in clocks:
            seen, counts, lengths = set(), Counter(), Counter()
            label = clock["timestamp"]
            interval = number(clock["represented_seconds"])
            # Opening labels have no elapsed time yet in the current interval.
            elapsed = number(clock["elapsed_seconds"]) - number(clock["represented_interval_start_seconds"])
            if elapsed not in (0., interval):
                raise ValueError("Unsupported represented interval clock")
            for _ in features:
                row = next(reader, None)
                if row is None or any(row[k] != str(clock[k]) for k in
                                      ("timestamp","elapsed_seconds","represented_interval_start_seconds","represented_seconds")):
                    raise ValueError("Incomplete or inconsistent segment-frame clock")
                sid = row["segment_id"]
                props = features[sid]["properties"]
                if sid in seen or row["road_id"] != props["road_id"] or row["coverage"] != props["coverage"]:
                    raise ValueError("Segment-frame identity or coverage mismatch")
                if any(row[k] != (provenance[k] or "") for k in ("source_run_id","p7_run_id","event_id")):
                    raise ValueError("Segment-frame lineage mismatch")
                seen.add(sid)
                wet = row["flood_status"] == "flooded"
                duration = durations[sid] + wet*elapsed if row["known_flooded_length_m"] != "" else None
                result = decision(row, label, duration, policy, provenance)
                durations[sid] += wet*interval
                counts[result["passability"]] += 1
                lengths[result["passability"]] += props["segment_length_m"]
                item = dict(segment_id=sid, road_id=props["road_id"], **result)
                if writer is None:
                    writer = csv.DictWriter(dst, item.keys())
                    writer.writeheader()
                writer.writerow(item)
            frame_stats.append(dict(timestamp=label, by_passability=statistics(counts, lengths)))
        if next(reader, None) is not None:
            raise ValueError("Unexpected additional segment-frame rows")

    counts, lengths = Counter(), Counter()
    for sid, feature in features.items():
        props = feature["properties"]
        duration = props["known_flood_duration_s"]
        if duration is not None and not math.isclose(duration, durations[sid]):
            raise ValueError("Event and frame wet-duration totals disagree")
        if any(props[k] != provenance[k] for k in ("source_run_id","p7_run_id","event_id")):
            raise ValueError("Event segment lineage mismatch")
        props.update(decision(props, clocks[-1]["timestamp"], duration, policy, provenance))
        counts[props["passability"]] += 1
        lengths[props["passability"]] += props["segment_length_m"]
    collection["assessment_scope"] = "event_envelope"
    write_json(out/"segment_event.geojson", collection)
    write_json(out/"summary.json", dict(**provenance, policy=policy, frame_count=len(clocks),
               segment_count=len(features), frames=frame_stats, event=statistics(counts, lengths)))


def assess(root, impact_id, config_path=None):
    folder, impact = upstream(root, "road-flood-impact", impact_id)
    interface, spatial = upstream(root, "P7-P8-road-interface", impact["interface_run_id"])
    interface_manifest = attested(root, impact, interface/"manifest.json", "inputs")
    graph_record, = [i for i in spatial["inputs"] if i["format"] == "graphml"]
    base = folder/"road_impact"
    geometry, series, stats = [attested(root, impact, base/name, "outputs") for name in
                               ("segment_event.geojson","segment_timeseries.csv","network_summary.json")]
    policy_path = config_path or root/"config/road_passability.json"
    run = str(uuid4())
    out = root/"data/runs"/run/"passability"
    with simulation_run(root, STAGE, [folder/"manifest.json", interface_manifest, geometry, series, stats],
                        [out], [policy_path], run_id=run) as record:
        policy = load_json(policy_path)
        validate_policy(policy)
        provenance = {k:impact[k] for k in ("source_run_id","p7_run_id","event_id")}
        provenance.update(impact_run_id=impact_id, policy_sha256=checksum(policy_path),
                          impact_depth_threshold_m=impact["depth_threshold_m"])
        summary = load_json(stats)
        if summary["source_event"] != impact["source_event"] or summary["depth_threshold_m"] != impact["depth_threshold_m"]:
            raise ValueError("Task 4.2 summary and manifest disagree")
        publish(out, geometry, series, summary, policy, provenance)
        record.update(**provenance, criteria=policy, graph_input=graph_record, source_event=impact["source_event"],
                      interface_run_id=spatial["run_id"])
        validation_results(record, dict(complete_segment_frames=True, event_duration_consistent=True))
    return run


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--impact-run", required=True)
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    print(json.dumps(dict(passability_run=assess(ROOT, args.impact_run, args.config))))
