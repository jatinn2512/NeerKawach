"""Calculate modeled road exposure from a verified P7/P8 spatial interface."""
import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
from uuid import uuid4

from coupling_inputs import attested, load_json, upstream
from generate_inundation import risk_class, validate_config, write_csv, write_json
from road_flood_interface import ROOT, STAGE, frame_values, load_event
from run_manifest import simulation_run, validation_results


@dataclass
class Segment:
    feature: dict
    cells: list
    covered: float
    nodata: float
    outside: float

    @property
    def length(self):
        return self.feature["properties"]["segment_length_m"]

    @property
    def coverage(self):
        if self.covered:
            return "partial" if self.nodata or self.outside else "full"
        if self.outside and self.nodata:
            return "unknown"
        return "out_of_domain" if self.outside else "nodata"

    def exposure(self, depths, config):
        wet_lengths = []
        integrated = peak = 0.
        for row, col, length in self.cells:
            depth = float(depths[row, col])
            peak = max(peak, depth)
            integrated += depth * length
            if depth >= config["depth_threshold_m"]:
                wet_lengths.append(length)
        affected = math.fsum(wet_lengths)
        status = "flooded" if affected else "non_flooded" if self.coverage == "full" else "unknown"
        return dict(coverage=self.coverage, flood_status=status,
                    max_depth_m=peak if self.covered else None,
                    mean_depth_m=integrated/self.covered if self.covered else None,
                    severity=risk_class(peak, config)[0] if self.covered else None,
                    known_flooded_length_m=affected if self.covered else None,
                    known_flooded_proportion=affected/self.length if self.covered else None,
                    flooded_proportion_of_covered=affected/self.covered if self.covered else None)


def read_segments(geometry, intersections, event):
    segments = []
    by_id = defaultdict(list)
    with intersections.open(newline="") as stream:
        for row in csv.DictReader(stream):
            by_id[row["segment_id"]].append(row)
    for feature in load_json(geometry)["features"]:
        cells, nodata, outside = [], 0., 0.
        for record in by_id.pop(feature["id"]):
            length = float(record["length_m"])
            if not math.isfinite(length) or length <= 0:
                raise ValueError("Invalid intersection length")
            if record["domain"] == "outside" and record["row"] == record["col"] == "":
                outside += length
                continue
            row, col = int(record["row"]), int(record["col"])
            if not (0 <= row < event.valid.shape[0] and 0 <= col < event.valid.shape[1]):
                raise ValueError("Intersection references an invalid cell")
            if event.valid[row, col] and record["domain"] == "valid":
                cells.append((row, col, length))
            elif not event.valid[row, col] and record["domain"] == "nodata":
                nodata += length
            else:
                raise ValueError("Intersection and P7 mask disagree")
        seg = Segment(feature, cells, math.fsum(v for _, _, v in cells), nodata, outside)
        if not math.isclose(seg.length, seg.covered+nodata+outside, rel_tol=1e-12):
            raise ValueError("Incomplete segment length partition")
        segments.append(seg)
    if by_id or not segments:
        raise ValueError("Intersection and segment identifiers disagree")
    return segments


def network_stats(metrics):
    return dict(segments_by_coverage=dict(Counter(r["coverage"] for r in metrics)),
                segments_by_flood_status=dict(Counter(r["flood_status"] for r in metrics)),
                segments_by_known_severity=dict(Counter(r["severity"] or "unknown" for r in metrics)),
                known_flooded_length_m=math.fsum(r["known_flooded_length_m"] for r in metrics
                                                if r["known_flooded_length_m"] is not None)
                if any(r["max_depth_m"] is not None for r in metrics) else None)


def evaluate(out, segments, event, config, lineage):
    out.mkdir()
    histories = [dict(first_flood_timestamp=None, peak_depth_timestamp=None,
                      known_flood_duration_s=0. if seg.covered else None) for seg in segments]
    peaks = [-1.] * len(segments)
    stats = []
    with (out/"segment_timeseries.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = None
        for path, clock, values in frame_values(event):
            time = {k:clock[k] for k in ("timestamp", "elapsed_seconds", "represented_interval_start_seconds", "represented_seconds")}
            metrics = []
            for i, seg in enumerate(segments):
                measure = seg.exposure(values, config)
                metrics.append(measure)
                item = dict(segment_id=seg.feature["id"], road_id=seg.feature["properties"]["road_id"],
                            **lineage, depth_product=path.name, **time, **measure)
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=item.keys())
                    writer.writeheader()
                writer.writerow(item)
                history = histories[i]
                if measure["flood_status"] == "flooded":
                    history["known_flood_duration_s"] += float(time["represented_seconds"])
                    if history["first_flood_timestamp"] is None:
                        history["first_flood_timestamp"] = time["timestamp"]
                if seg.covered and measure["max_depth_m"] > peaks[i]:
                    peaks[i] = measure["max_depth_m"]
                    history["peak_depth_timestamp"] = time["timestamp"]
            stats.append(dict(**time, **network_stats(metrics)))

    features = []
    event_rows = []
    for seg, history in zip(segments, histories):
        measure = seg.exposure(event.maximum, config)
        item = dict(**lineage, segment_length_m=seg.length, covered_length_m=seg.covered,
                    outside_length_m=seg.outside, nodata_length_m=seg.nodata, **measure, **history)
        feature = seg.feature
        features.append(dict(feature, properties=dict(feature["properties"], **item)))
        event_rows.append(dict(segment_id=feature["id"], road_id=feature["properties"]["road_id"], **item))
    write_csv(out/"segment_event.csv", event_rows, list(event_rows[0]))
    write_json(out/"segment_event.geojson", dict(type="FeatureCollection", features=features))
    summary = dict(**lineage, source_event=event.source, depth_units="m",
                   depth_threshold_m=config["depth_threshold_m"], risk_classification=config["risk_classification"],
                   segment_count=len(segments), frame_count=len(stats),
                   network_length_m=math.fsum(s.length for s in segments),
                   covered_length_m=math.fsum(s.covered for s in segments),
                   nodata_length_m=math.fsum(s.nodata for s in segments), outside_length_m=math.fsum(s.outside for s in segments),
                   event_maximum=network_stats(event_rows), frames=stats)
    write_json(out/"network_summary.json", summary)


def assess(root, interface_id, config_path=None):
    folder, parent = upstream(root, STAGE, interface_id)
    p7_id = parent["p7_run_id"]
    p7_folder, _ = upstream(root, "P7", p7_id)
    manifest_path = attested(root, parent, p7_folder/"manifest.json", "inputs")
    geometry, intersections = [attested(root, parent, folder/"interface"/name, "outputs")
                               for name in ("segments.geojson", "intersections.csv")]
    run = str(uuid4())
    out = root/"data/runs"/run/"road_impact"
    with simulation_run(root, "road-flood-impact", [folder/"manifest.json", geometry, intersections, manifest_path],
                        [out], [config_path] if config_path else [], run_id=run) as record:
        event = load_event(root, p7_id)
        if parent["source_event"] != event.source:
            raise ValueError("Interface and P7 source lineage disagree")
        config = load_json(config_path) if config_path else event.settings
        validate_config(config)
        segments = read_segments(geometry, intersections, event)
        lineage = dict(p7_run_id=p7_id, source_run_id=event.source["source_run_id"],
                       event_id=event.source.get("event"), depth_basis="simulated_surface_water")
        evaluate(out, segments, event, config, lineage)
        record.update(**lineage, source_event=event.source, interface_run_id=interface_id,
                      threshold_source=str(config_path) if config_path else "P7 manifest configuration",
                      depth_threshold_m=config["depth_threshold_m"], risk_classification=config["risk_classification"])
        validation_results(record, dict(input_lineage_verified=True, lengths_conserved=True, event_maximum_verified=True))
    return run


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--interface-run", required=True)
    cli.add_argument("--config", type=Path, help="Override the P7 depth threshold and class configuration")
    args = cli.parse_args()
    print(json.dumps(dict(impact_run=assess(ROOT, args.interface_run, args.config))))
