"""Replay recorded node rates in native SWMM without the surface solver.

Optional longitudinal refinement is a diagnostic of the existing modeled profile.
No resulting node, link, storage estimate or external flux is published as infrastructure.
"""
import argparse
import csv
import json
import math
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from pyswmm import Links, Nodes, Simulation, SystemStats
from swmm.toolkit import solver

from coupling_inputs import attested, load_json, upstream
from run_manifest import simulation_run
from water_budget import budget


def terminal_model(text, link_ids, count):
    """Conserve total length, slope and section. Internal vertices have zero ponded area."""
    if count < 1:
        raise ValueError("At least one numerical reach is required")
    sections = {}
    for line in text.splitlines():
        line = line.partition(";")[0].strip()
        if line.startswith("["):
            section = line.strip("[]")
            sections[section] = []
        elif line:
            sections[section].append(line.split())
    junctions = {row[0]:row for row in sections["JUNCTIONS"]}
    conduits = {row[0]:row for row in sections["CONDUITS"]}
    shapes = {row[0]:row for row in sections["XSECTIONS"]}
    children, internal = {}, {}
    for key in link_ids:
        row, shape = conduits[key], shapes[key]
        start, end = row[1:3]
        a,b = junctions[start], junctions[end]
        if (shape[1] != "CIRCULAR" or any(float(x) != 0 for x in row[5:]) or
                a[2:5] != b[2:5] or float(a[3]) != 0):
            raise ValueError("Replay expects a zero-offset, initially dry modeled circular conduit")
        vertices = [f"section_{key}_{i}" for i in range(1,count)]
        chain = [start,*vertices,end]
        ids = [key] + [f"reach_{key}_{i}" for i in range(1,count)]
        if set(vertices) & junctions.keys() or set(ids[1:]) & conduits.keys():
            raise ValueError("Numerical section identifier already in model")
        children[key], internal[key] = ids, vertices
        if count == 1:
            continue
        sections["CONDUITS"].remove(row)
        sections["XSECTIONS"].remove(shape)
        for i,node in enumerate(vertices,1):
            elevation = float(a[1]) + (float(b[1])-float(a[1]))*i/count
            sections["JUNCTIONS"].append([node, str(elevation), *a[2:5], "0"])
        for i,link in enumerate(ids):
            sections["CONDUITS"].append([link, chain[i],chain[i+1],str(float(row[3])/count),*row[4:]])
            sections["XSECTIONS"].append([link,*shape[1:]])
    model = text if count == 1 else "\n".join(
        f"[{section}]\n" + "\n".join(" ".join(r) for r in rows) for section,rows in sections.items())+"\n"
    return model,children,internal


def run(root, source_id, link_ids, count, surcharge_method=None):
    source = root/"data/runs"/str(UUID(source_id))
    m = load_json(source/"manifest.json")
    if m["stage"] != "P6" or m["run_id"] != source_id or m["status"] not in {"succeeded","validation_failed"}:
        raise ValueError("Replay requires a completed P6 solve, including retained numerical failures")
    data = source/"coupling"
    inp = attested(root,m,data/"input/bellandur_coupled_zero_rain.inp","outputs")
    balance = attested(root,m,data/"results/coupling_water_balance.json","outputs")
    p5, manifest5 = upstream(root,"P5",m["configuration"]["p5_run"])
    assessment = attested(root,manifest5,p5/"metadata/component_assessment.json","outputs")
    attested(root,m,assessment,"inputs")
    components = [c for c in load_json(assessment)["components"] if set(link_ids).intersection(c["link_ids"])]
    if (not link_ids or any(c["boundary_type"] != "closed_terminal_junction" for c in components)
            or len(link_ids) != len(set(link_ids))
            or set(link_ids)-{k for c in components for k in c["link_ids"]}):
        raise ValueError("Select original modeled conduits in closed-terminal components")
    run_id = str(uuid4())
    folder = root/"data/runs"/run_id/"replay"
    with simulation_run(root,"P6-diagnostic",[source/"manifest.json",inp,balance,assessment],[folder],run_id=run_id) as rec:
        folder.mkdir()
        rec["configuration"].update(source_run=source_id, diagnostic_links=link_ids, subreaches=count)
        model, children, internal = terminal_model(inp.read_text(encoding="utf-8"), link_ids,count)
        unmodified = count == 1 and surcharge_method is None
        if surcharge_method is not None:
            if surcharge_method not in {"EXTRAN", "SLOT"}:
                raise ValueError("Unknown SWMM surcharge method")
            option = "SURCHARGE_METHOD " + surcharge_method
            model, changes = re.subn(r"(?im)^\s*SURCHARGE_METHOD[ \t]+\w+.*$", option, model)
            if not changes:
                model = model.replace("[OPTIONS]", "[OPTIONS]\n" + option)
            rec["configuration"]["surcharge_method"] = surcharge_method
        path = folder/"replay.inp"
        path.write_text(model,encoding="utf-8")
        archive = load_json(balance)
        schedule = archive["inlet_reservations"]
        prior = {c["component_id"]:c for c in archive["hydraulic_components"]}
        rows = []
        with Simulation(str(path),str(folder/"replay.rpt"),str(folder/"replay.out")) as sim:
            sim.start()
            nodes,links = Nodes(sim),Links(sim)
            stats = SystemStats(sim)
            groups = {}
            for c in components:
                ns = [nodes[n] for n in c["node_ids"]]
                vertices = [nodes[n] for k in c["link_ids"] for n in internal.get(k,[])]
                ls = [links[lid] for k in c["link_ids"] for lid in children.get(k,[k])]
                groups[c["component_id"]] = ns,vertices,ls

            flood_nodes = [node for original, vertices, _ in groups.values() for node in original + vertices]
            last_flow = {node.nodeid: node.flooding for node in flood_nodes}
            flood_volumes = dict.fromkeys(last_flow, 0.0)

            def state(original_nodes, vertices, component_links):
                component_nodes = [*original_nodes, *vertices]
                node_store = sum(n.volume for n in component_nodes)
                link_store = sum(link.volume for link in component_links)
                admitted = sum(n.statistics["lateral_infow_vol"] for n in original_nodes)
                flood = sum(flood_volumes[n.nodeid] for n in component_nodes)
                return node_store,link_store,admitted,flood

            initial = {k:state(*g) for k,g in groups.items()}
            previous = initial.copy()
            elapsed = 0
            duration = round((sim.end_time-sim.start_time).total_seconds()*1000)
            if not schedule or len(schedule) != len(archive["exchange_steps"]):
                raise ValueError("Replay input clock is incomplete")
            receivers = set(schedule[0]["prescribed_rate_by_node_cms"])
            for window, exchange in zip(schedule, archive["exchange_steps"]):
                interval_end = datetime.fromisoformat(exchange["end"]).replace(tzinfo=None)
                boundary = round((interval_end-sim.start_time).total_seconds()*1000)
                rates = window["prescribed_rate_by_node_cms"]
                if (set(rates) != receivers or window["timestamp"] != exchange["end"]
                        or not elapsed < boundary <= duration):
                    raise ValueError("Incomplete or misaligned recorded rate schedule")
                for node_id, rate in rates.items():
                    if not math.isfinite(rate) or rate < 0:
                        raise ValueError("Invalid recorded admission rate")
                    nodes[node_id].generated_inflow(rate)
                while elapsed < boundary:
                    days = solver.swmm_step()
                    now = round(days*86400000) if days else duration
                    if not elapsed < now <= boundary:
                        raise ValueError("SWMM skipped a forcing boundary")
                    seconds = (now - elapsed) / 1000
                    for node in flood_nodes:
                        key = node.nodeid
                        flow = node.flooding
                        flood_volumes[key] += (last_flow[key] + flow) * seconds / 2
                        last_flow[key] = flow
                    elapsed = now
                for key,g in groups.items():
                    old = previous[key]
                    node_store, link_store, admitted, flooded = previous[key] = state(*g)
                    interval_in = admitted - old[2]
                    interval_flood = flooded - old[3]
                    if unmodified:
                        expected = sum(window["native_admission_by_node_m3"][node.nodeid] for node in g[0])
                        if not math.isclose(interval_in, expected, rel_tol=0, abs_tol=1e-6):
                            raise ValueError("Unmodified replay disagrees with measured interval admission")
                    residual = budget(interval_in, interval_flood, sum(old[:2]), node_store+link_store)["residual_m3"]
                    rows.append(dict(end_s=elapsed/1000, component=key, admitted_m3=interval_in,
                        flooded_m3=interval_flood, node_storage_m3=node_store, link_storage_m3=link_store,
                        residual_m3=residual, cumulative_residual_m3=admitted-flooded+sum(initial[key][:2])-node_store-link_store))
            if elapsed != duration:
                raise ValueError("Recorded rate schedule ended before SWMM")
            native = stats.routing_stats
            extra_flood = sum(flood_volumes[n.nodeid] for _, vertices, _ in groups.values() for n in vertices)
        with (folder/"intervals.csv").open("w",newline="") as f:
            writer = csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        final = {r["component"]:r for r in rows[-len(groups):]}
        if unmodified:
            mismatch = max(abs(final[k]["cumulative_residual_m3"]-prior[k]["residual_m3"]) for k in groups)
            if mismatch > 1e-6 or not math.isclose(native["routing_error"],
                    archive["swmm_solver"]["flow_routing_continuity_error_percent"],abs_tol=1e-7):
                raise ValueError("Unmodified native replay disagrees with archived P6")
        result = dict(run_id=run_id, source_run=source_id, subdivisions=count,
                      engine_continuity_percent=native["routing_error"], internal_vertex_flood_m3=extra_flood,
                      final_component_states=final, diagnostic_only=True)
        if surcharge_method is not None:
            result["surcharge_method"] = surcharge_method
        (folder/"summary.json").write_text(json.dumps(result,indent=2)+"\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--links", nargs="+", required=True)
    parser.add_argument("--subreaches", type=int, default=1)
    parser.add_argument("--surcharge-method", choices=["EXTRAN", "SLOT"])
    args = parser.parse_args()
    print(json.dumps(run(Path(__file__).resolve().parents[2], args.source_run,args.links,args.subreaches,
                         args.surcharge_method)))
