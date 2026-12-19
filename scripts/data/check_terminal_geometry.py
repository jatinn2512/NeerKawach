"""Compare dry-end storage laws against an archived, closed-terminal SWMM trajectory."""
import argparse
import csv
import json
import math
from pathlib import Path
from uuid import UUID

from coupling_inputs import attested, load_json


def segment_area(y, diameter):
    radius = diameter / 2
    if not 0 <= y <= diameter or diameter <= 0:
        raise ValueError("Circular segment depth must be between invert and crown")
    return (radius**2 * math.acos(1-y/radius)
            - (radius-y)*math.sqrt(y*(diameter-y)))


def pool_volume(y, diameter, length, drop):
    """Horizontal free surface intersecting a uniformly sloping, partly wet circular reach."""
    if not 0 <= y <= drop or drop <= 0 or length <= 0:
        raise ValueError("Pool must terminate within a positive-length sloping reach")
    # Integral of the segment area from dry depth to y, times length per unit drop.
    return length/drop * ((y-diameter/2)*segment_area(y, diameter)
                          + (2/3)*(y*(diameter-y))**1.5)


def endpoint_depth(volume, diameter, length):
    """Inverse of the native endpoint-mean volume at a single wet end."""
    lo, hi = 0., diameter
    if not 0 <= volume <= length*segment_area(hi, diameter)/2:
        raise ValueError("The trial would reach the crown")
    for _ in range(55):
        mid = (lo+hi)/2
        if length*segment_area(mid, diameter)/2 < volume:
            lo = mid
        else:
            hi = mid
    return (lo+hi)/2


def check(root, run, link_ids):
    folder = root/"data/runs"/str(UUID(run))
    manifest = load_json(folder/"manifest.json")
    if manifest["stage"] != "P6" or manifest["run_id"] != run:
        raise ValueError("Expected a P6 run")
    results = folder/"coupling/results"
    source = attested(root, manifest, folder/"coupling/input/bellandur_coupled_zero_rain.inp", "outputs")
    balance = load_json(attested(root, manifest, results/"coupling_water_balance.json", "outputs"))
    nodes_path = attested(root, manifest, results/"swmm_node_timeseries.csv", "outputs")
    links_path = attested(root, manifest, results/"swmm_link_timeseries.csv", "outputs")
    ledger = attested(root, manifest, root/balance["component_intervals"], "outputs")
    sections = {}
    for line in source.read_text(encoding="utf-8").splitlines():
        line = line.partition(";")[0].strip()
        if line.startswith("["):
            section = line.strip("[]")
            sections[section] = {}
        elif line:
            fields = line.split()
            sections[section][fields[0]] = fields[1:]
    result = {}
    for link in link_ids:
        start, end, length, _, offset1, offset2, *_ = sections["CONDUITS"][link]
        shape, diameter, _, _, _, barrels = sections["XSECTIONS"][link]
        length, diameter = float(length), float(diameter)
        drop = float(sections["JUNCTIONS"][start][0])-float(sections["JUNCTIONS"][end][0])
        if (shape != "CIRCULAR" or int(barrels) != 1 or drop < diameter
                or float(offset1) != 0 or float(offset2) != 0):
            raise ValueError("Trial requires a single zero-offset circular reach with its crown below the upstream invert")
        component = next(c for c in balance["hydraulic_components"] if end in c["node_ids"])
        if component["boundary"] != "closed_terminal_junction" or component["output_m3"] != 0:
            raise ValueError("Trial requires a closed component with zero discharge and flooding")
        with nodes_path.open(newline="") as stream:
            wet = {}
            for row in csv.DictReader(stream):
                depth = float(row["depth_m"])
                if row["node_id"] == start and depth != 0:
                    raise ValueError("Upstream end became wet")
                if row["node_id"] == end:
                    if depth >= diameter or float(row["volume_m3"]) != 0:
                        raise ValueError("Wet node reached the crown or acquired storage")
                    wet[row["timestamp"]] = depth
        observed = {}
        with links_path.open(newline="") as stream:
            for row in csv.DictReader(stream):
                if row["link_id"] == link:
                    if float(row["flow_cms"]) != 0:
                        raise ValueError("Observed through-flow violates the dry-end trial assumption")
                    observed[row["timestamp"]] = float(row["volume_m3"])
        with ledger.open(newline="") as stream:
            intervals = [r for r in csv.DictReader(stream) if r["component_id"] == component["component_id"]]
        admitted = max_stock_error = max_consistency_error = 0.
        if not intervals or not observed or len(wet) != len(observed):
            raise ValueError("Missing hydraulic trajectory")
        first = intervals[0]
        if (float(first["admitted_m3"]) != 0 or wet[first["end"]] != 0
                or abs(float(first["residual_m3"])) > 1e-7):
            raise ValueError("Trial requires an observed initial dry interval")
        initial_link = observed[first["end"]]
        for row in intervals:
            stamp = row["end"]
            admitted += float(row["admitted_m3"])
            if abs(float(row["final_storage_m3"])-observed[stamp] - (component["initial_storage_m3"]-initial_link)) > 1e-7:
                raise ValueError("Storage changed outside the selected conduit")
            trial_depth = endpoint_depth(initial_link+admitted, diameter, length)
            max_consistency_error = max(max_consistency_error,
                abs(length*segment_area(trial_depth, diameter)/2-initial_link-admitted))
            max_stock_error = max(max_stock_error, abs(float(row["cumulative_residual_m3"])))
        result[link] = dict(component=component["component_id"], intervals=len(intervals),
            native_final_depth_m=wet[stamp], endpoint_consistent_final_depth_m=trial_depth,
            native_final_conduit_m3=observed[stamp], native_peak_local_error_m3=max_stock_error,
            trial_max_inversion_error_m3=max_consistency_error, admitted_m3=admitted,
            slope_pool_at_native_depth_m3=pool_volume(wet[stamp], diameter, length, drop),
            slope_pool_at_crown_m3=pool_volume(diameter, diameter, length, drop))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--links", nargs="+", required=True)
    args = parser.parse_args()
    print(json.dumps(check(Path(__file__).resolve().parents[2], args.source_run, args.links), indent=2))
