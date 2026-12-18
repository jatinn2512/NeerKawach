"""Generate the maximum defensible P4-derived EPA SWMM model for P5.

Every P4 component containing valid drainage links is represented in the same
SWMM input without adding links between components. The historic synthetic benchmark uses an assumed free boundary at one endpoint. Linked components without a verified outfall use explicitly labelled
closed terminal junction boundaries; isolated terrain candidates remain
excluded because they have no P4 hydraulic link to represent.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import rasterio
from rasterio.warp import transform as project_points

from uuid import UUID, uuid4
from build_drainage_network import validate_collections
from process_dem import BUFFERED_TIF
from run_manifest import checksum, simulation_run


ROOT = Path(__file__).resolve().parents[2]
AREA_PATH = ROOT / "config" / "study_area.json"
CONFIG_PATH = ROOT / "config" / "swmm_model.json"
NODES_PATH = ROOT / "data" / "drainage" / "processed" / "drainage_nodes.geojson"
LINKS_PATH = ROOT / "data" / "drainage" / "processed" / "drainage_links.geojson"
STORM_PATH = ROOT / "data" / "swmm" / "tests" / "synthetic_storm.json"
MODEL_DIR = ROOT / "data" / "swmm" / "models"
MODEL_PATH = MODEL_DIR / "bellandur_prototype.inp"
METADATA_DIR = ROOT / "data" / "swmm" / "metadata"
METADATA_PATH = METADATA_DIR / "component_assessment.json"
MAPPING_PATH = METADATA_DIR / "p4_to_swmm_mapping.json"
COVERAGE_PATH = METADATA_DIR / "subcatchment_coverage.json"
SUBCATCHMENT_GEOJSON_PATH = METADATA_DIR / "subcatchments.geojson"
SCRIPT_VERSION = "p5-swmm-model-builder-3.0.0"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_storm(path: Path) -> dict:
    storm = load_json(path)
    records = storm.get("records", [])
    if storm.get("source") != "synthetic_test":
        raise ValueError("P5 fixture must remain explicitly labelled synthetic_test")
    timestep = float(storm.get("timestep_seconds", 0))
    if timestep != 300 or storm.get("units") != "mm_per_timestep" or not records:
        raise ValueError("Synthetic storm requires 300-second timestep, mm_per_timestep units and records")
    start = datetime.fromisoformat(records[0]["timestamp"].replace("Z", "+00:00"))
    for i, record in enumerate(records):
        stamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
        if (stamp.utcoffset() != timedelta(0) or stamp.second or stamp.microsecond
                or stamp != start + timedelta(seconds=i*timestep)):
            raise ValueError("Synthetic storm requires consecutive UTC five-minute intervals")
        value = record.get("rainfall_mm")
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("Synthetic storm rainfall must be finite and non-negative")
    return storm


def dt_parts(timestamp: str) -> tuple[str, str]:
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    return value.strftime("%m/%d/%Y"), value.strftime("%H:%M")


def hours_to_days(hours: float) -> float:
    return hours / 24.0


def fmt(value: float | int | None) -> str:
    if value is None or not math.isfinite(value):
        raise ValueError(f"Missing or nonfinite SWMM input: {value}")
    return f"{float(value):.6f}".rstrip("0").rstrip(".")


def project_lonlat(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    lons = [point[0] for point in points]
    lats = [point[1] for point in points]
    xs, ys = project_points("EPSG:4326", "EPSG:32643", lons, lats)
    return list(zip(xs, ys))


def polygon_area(points: list[tuple[float, float]]) -> float:
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, points[1:])) / 2.0)


def make_subcatchments(area: dict, nodes: dict, junction_ids: list[str], assumptions: dict, component_by_node: dict) -> tuple[list[dict], dict, dict]:
    bbox = area["bbox"]
    west, east = float(bbox["min_lon"]), float(bbox["max_lon"])
    south, north = float(bbox["min_lat"]), float(bbox["max_lat"])
    target_cell_m = float(assumptions["prototype_subcatchment_grid_cell_size_m"])
    if target_cell_m <= 0:
        raise ValueError("prototype_subcatchment_grid_cell_size_m must be positive")
    east_west_m = math.dist(project_lonlat([(west, south), (east, south)])[0], project_lonlat([(west, south), (east, south)])[1])
    north_south_m = math.dist(project_lonlat([(west, south), (west, north)])[0], project_lonlat([(west, south), (west, north)])[1])
    columns = max(1, math.ceil(east_west_m / target_cell_m))
    rows = max(1, math.ceil(north_south_m / target_cell_m))
    junction_points = {node_id: (float(nodes[node_id]["coordinates"][0]), float(nodes[node_id]["coordinates"][1])) for node_id in junction_ids}
    junction_xy = {node_id: project_lonlat([point])[0] for node_id, point in junction_points.items()}
    cells = []
    features = []
    for row in range(rows):
        lat0 = south + (north - south) * row / rows
        lat1 = south + (north - south) * (row + 1) / rows
        for column in range(columns):
            lon0 = west + (east - west) * column / columns
            lon1 = west + (east - west) * (column + 1) / columns
            polygon_lonlat = [(lon0, lat0), (lon1, lat0), (lon1, lat1), (lon0, lat1), (lon0, lat0)]
            polygon_xy = project_lonlat(polygon_lonlat)
            area_m2 = polygon_area(polygon_xy)
            centroid = ((lon0 + lon1) / 2.0, (lat0 + lat1) / 2.0)
            centroid_xy = project_lonlat([centroid])[0]
            outlet_node_id = min(junction_ids, key=lambda node_id: math.dist(centroid_xy, junction_xy[node_id]))
            distance_m = math.dist(centroid_xy, junction_xy[outlet_node_id])
            subcatchment_id = f"SC{len(cells) + 1:03d}"
            cells.append({"subcatchment_id": subcatchment_id, "row": row, "column": column, "area_m2": area_m2, "area_ha": area_m2 / 10000.0, "centroid_lon": centroid[0], "centroid_lat": centroid[1], "outlet_node_id": outlet_node_id, "outlet_component_id": component_by_node[outlet_node_id], "routing_source": "prototype_subcatchment", "routing_method": "nearest_P4_simulated_junction_centroid", "verified_drainage_connection": False, "prototype_boundary_source": "model_assumption", "centroid_to_outlet_distance_m": distance_m, "geometry": polygon_lonlat})
            features.append({"type": "Feature", "id": subcatchment_id, "properties": {key: value for key, value in cells[-1].items() if key != "geometry"}, "geometry": {"type": "Polygon", "coordinates": [[list(point) for point in polygon_lonlat]]}})
    boundary = []
    boundary.extend((west + (east - west) * column / columns, south) for column in range(columns + 1))
    boundary.extend((east, south + (north - south) * row / rows) for row in range(1, rows + 1))
    boundary.extend((west + (east - west) * column / columns, north) for column in range(columns - 1, -1, -1))
    boundary.extend((west, south + (north - south) * row / rows) for row in range(rows - 1, 0, -1))
    boundary.append(boundary[0])
    canonical_area_m2 = polygon_area(project_lonlat(boundary))
    modeled_area_m2 = sum(cell["area_m2"] for cell in cells)
    area_residual_m2 = canonical_area_m2 - modeled_area_m2
    residual_fraction = abs(area_residual_m2) / canonical_area_m2 if canonical_area_m2 else 1.0
    if residual_fraction > float(assumptions["full_area_max_residual_fraction"]):
        raise ValueError(f"Subcatchment tiling residual is materially large: {residual_fraction:.6f}")
    if modeled_area_m2 / canonical_area_m2 < float(assumptions["full_area_min_coverage_fraction"]):
        raise ValueError("Subcatchment coverage is materially incomplete")
    coverage = {
        "processing_script": SCRIPT_VERSION,
        "canonical_study_area_config": "config/study_area.json",
        "canonical_bbox": bbox,
        "canonical_crs": area.get("crs"),
        "working_crs": "EPSG:32643",
        "configured_approximate_area_km2": float(area["approximate_area_km2"]),
        "canonical_bbox_area_m2_projected": canonical_area_m2,
        "canonical_bbox_area_km2_projected": canonical_area_m2 / 1e6,
        "modeled_subcatchment_area_m2": modeled_area_m2,
        "modeled_subcatchment_area_km2": modeled_area_m2 / 1e6,
        "modeled_subcatchment_area_ha": modeled_area_m2 / 10000.0,
        "coverage_percentage": modeled_area_m2 / canonical_area_m2 * 100.0,
        "subcatchment_count": len(cells),
        "grid": {"target_cell_size_m": target_cell_m, "rows": rows, "columns": columns, "deterministic_geometry": "regular EPSG:4326 bbox grid; each cell projected to EPSG:32643 for area and nearest-node distance"},
        "area_statistics": {"minimum_m2": min(cell["area_m2"] for cell in cells), "maximum_m2": max(cell["area_m2"] for cell in cells), "mean_m2": modeled_area_m2 / len(cells), "minimum_ha": min(cell["area_ha"] for cell in cells), "maximum_ha": max(cell["area_ha"] for cell in cells)},
        "gaps": {"gap_area_m2": max(0.0, area_residual_m2), "gap_fraction": max(0.0, area_residual_m2) / canonical_area_m2, "material_gap": False, "method": "grid cells tile the canonical bbox; residual is projected polygon rounding"},
        "overlaps": {"overlap_area_m2": max(0.0, -area_residual_m2), "overlap_fraction": max(0.0, -area_residual_m2) / canonical_area_m2, "material_overlap": False, "method": "disjoint row/column intervals generate shared boundaries only"},
        "routing_strategy": "Every full-area prototype subcatchment routes lateral runoff directly to its nearest existing P4 simulated junction by centroid distance. This is a prototype runoff allocation and does not create a municipal pipe, link, outfall, or verified drainage connection.",
        "routing_source": "prototype_subcatchment",
        "subcatchments": cells,
    }
    geojson = {"type": "FeatureCollection", "name": "p5_full_area_prototype_subcatchments", "crs": {"type": "name", "properties": {"name": "EPSG:4326"}}, "features": features}
    return cells, coverage, geojson


def feature_geometry_valid(feature: dict) -> bool:
    geometry = feature.get("geometry") or {}
    coordinates = geometry.get("coordinates")
    return geometry.get("type") == "LineString" and isinstance(coordinates, list) and len(coordinates) >= 2 and all(isinstance(point, list) and len(point) >= 2 for point in coordinates)


def component_audit(component_id: str, component: list[str], component_links: list[dict], nodes: dict, outfall_id: str | None) -> dict:
    degree = Counter()
    for link in component_links:
        degree[link["from_node"]] += 1
        degree[link["to_node"]] += 1
    node_features = [nodes[node_id] for node_id in component]
    linked = bool(component_links)
    contains_outfall = outfall_id in component if outfall_id else False
    terrain_orphans = sorted(node_id for node_id in component if nodes[node_id].get("source") == "terrain_inferred")
    valid_geometry = all(feature_geometry_valid(link) for link in component_links) if linked else None
    valid_references = all(link["from_node"] in component and link["to_node"] in component for link in component_links) if linked else None
    if linked and valid_geometry and valid_references:
        status = "simulated"
        exclusion_reason = None
        suitable = True
        boundary_type = "assumed_free_outfall" if contains_outfall else "closed_terminal_junction"
        boundary_nodes = [outfall_id] if contains_outfall else sorted(node_id for node_id in component if degree[node_id] == 1)
        if not boundary_nodes:
            raise ValueError(f"{component_id} has no terminal node for the configured benchmark boundary")
    elif terrain_orphans and not linked:
        status = "excluded"
        exclusion_reason = "isolated terrain-inferred candidate; no P4 hydraulic link or verified outfall"
        suitable = False
        boundary_type = None
        boundary_nodes = []
    elif not linked:
        status = "excluded"
        exclusion_reason = "no usable P4 drainage link"
        suitable = False
        boundary_type = None
        boundary_nodes = []
    else:
        status = "excluded"
        exclusion_reason = "invalid P4 geometry or endpoint topology"
        suitable = False
        boundary_type = None
        boundary_nodes = []
    return {
        "component_id": component_id,
        "node_ids": component,
        "link_ids": [link["link_id"] for link in component_links],
        "node_count": len(component),
        "link_count": len(component_links),
        "node_types": dict(sorted(Counter(nodes[node_id].get("node_type", "unknown") for node_id in component).items())),
        "link_types": dict(sorted(Counter(link.get("link_type", "unknown") for link in component_links).items())),
        "provenance": {
            "node_sources": dict(sorted(Counter(nodes[node_id].get("source", "unknown") for node_id in component).items())),
            "link_sources": dict(sorted(Counter(link.get("source", "unknown") for link in component_links).items())),
        },
        "contains_outfall_candidate": contains_outfall,
        "terrain_inferred_orphan_nodes": terrain_orphans,
        "orphan_node_count": len(terrain_orphans),
        "geometric_continuity": {
            "valid_line_geometries": valid_geometry,
            "endpoint_node_references_valid": valid_references,
            "basis": "P4 link endpoint identifiers and valid LineString geometries; no inter-component geometry was created." if linked else "Not applicable: component contains no P4 link geometry.",
        },
        "suitable_for_hydraulic_simulation": suitable,
        "status": status,
        "boundary_type": boundary_type,
        "boundary_node_ids": boundary_nodes,
        "boundary_source": "model_assumption" if boundary_type else None,
        "exclusion_reason": exclusion_reason,
    }


MODEL_INPUTS = [NODES_PATH, LINKS_PATH, STORM_PATH, BUFFERED_TIF]


def network_inputs(p4_run):
    if p4_run is None:
        return NODES_PATH, LINKS_PATH, []
    run = ROOT / "data/runs" / str(UUID(p4_run))
    manifest = run / "manifest.json"
    record = load_json(manifest)
    if record["run_id"] != run.name or record["stage"] != "P4" or record["status"] != "succeeded":
        raise ValueError(f"Expected a successful P4 validation manifest at {manifest}")
    hashes = {item["path"]: item["sha256"] for item in record["outputs"]}
    nodes, links = (run / "validation" / p.name for p in (NODES_PATH, LINKS_PATH))
    for path in (nodes, links):
        if checksum(path) != hashes.get(path.relative_to(ROOT).as_posix()):
            raise ValueError(f"P4 validation manifest checksum mismatch for {path.name}")
    return nodes, links, [manifest]


def validate_configuration(config):
    routing = config["routing"]
    params = config["model_assumptions"]
    supported = {"method": "DYNWAVE", "flow_units": "CMS", "report_timestep_seconds": 300}
    if (any(routing.get(k) != v for k, v in supported.items())
            or type(routing["allow_ponding"]) is not bool
            or type(routing["hydraulic_timestep_seconds"]) is not int
            or not 1 <= routing["hydraulic_timestep_seconds"] <= 300):
        raise ValueError("Unsupported routing configuration for CMS five-minute benchmark")
    expected = {"source": "model_assumption", "conduit_shape": "CIRCULAR", "infiltration_method": "HORTON",
                "outfall_type": "FREE", "outfall_flap_gate": "NO", "closed_terminal_boundary_type": "closed_terminal_junction",
                "closed_terminal_boundary_source": "model_assumption",
                "subcatchment_strategy": "full_canonical_bbox_grid_routed_to_nearest_p4_simulated_junction"}
    if any(params.get(k) != v for k, v in expected.items()):
        raise ValueError("Unsupported benchmark hydraulic assumptions or boundary configuration")
    positive = ("conduit_diameter_m", "conduit_roughness_manning_n", "junction_max_depth_m",
                "subcatchment_width_m", "impervious_roughness_n", "pervious_roughness_n",
                "horton_dry_time_hours", "prototype_subcatchment_grid_cell_size_m", "invert_offset_below_ground_m")
    nonnegative = ("conduit_inlet_offset_m", "conduit_outlet_offset_m", "initial_link_flow_cms", "junction_initial_depth_m",
                   "junction_surcharge_depth_m", "junction_ponded_area_m2", "impervious_storage_mm",
                   "pervious_storage_mm", "horton_max_rate_mm_per_hour", "horton_min_rate_mm_per_hour",
                   "horton_decay_per_hour", "subcatchment_slope_percent", "impervious_percent", "percent_zero_impervious",
                   "full_area_max_residual_fraction", "full_area_min_coverage_fraction")
    for key in (*positive, *nonnegative):
        value = params.get(key)
        if type(value) not in (float, int) or not math.isfinite(value) or value < 0 or (key in positive and value == 0):
            raise ValueError(f"Invalid hydraulic parameter {key}: {value}")
    if (max(params["impervious_percent"], params["percent_zero_impervious"]) > 100
            or params["horton_min_rate_mm_per_hour"] > params["horton_max_rate_mm_per_hour"]
            or params["junction_initial_depth_m"] > params["junction_max_depth_m"]
            or not 0 < params["full_area_min_coverage_fraction"] <= 1
            or params["full_area_max_residual_fraction"] > 1):
        raise ValueError("Inconsistent benchmark hydraulic parameter ranges")
    if config["public_crs"] != "EPSG:4326" or config["working_crs"] != "EPSG:32643":
        raise ValueError("Unsupported P5 coordinate reference systems")
    for field, path in (("p4_nodes", NODES_PATH), ("p4_links", LINKS_PATH), ("rainfall_fixture", STORM_PATH),
                        ("canonical_study_area", AREA_PATH)):
        if ROOT / config[field] != path:
            raise ValueError(f"Unsupported configured input path for {field}")


def validate_model_rows(lines, junction_ids, outfall_id, model_links, cells):
    """Cross-check serialized engine identifiers and endpoints against validated P4."""
    sections = {}
    for line in lines:
        line = line.partition(";")[0].strip()
        if line.startswith("["):
            rows = sections.setdefault(line, [])
        elif line:
            rows.append(line.split())

    def indexed(section, expected):
        rows = sections[section]
        result = {row[0]: row[1:] for row in rows}
        if len(rows) != len(result) or set(result) != set(expected):
            raise ValueError(f"Inconsistent or duplicate SWMM identifiers in {section}")
        return result

    indexed("[JUNCTIONS]", junction_ids)
    indexed("[OUTFALLS]", [outfall_id])
    conduits = indexed("[CONDUITS]", model_links)
    sections_by_link = indexed("[XSECTIONS]", model_links)
    for key, link in model_links.items():
        start, end, length, roughness, *offsets = conduits[key]
        if ([start, end] != [link["from_node"], link["to_node"]] or start not in junction_ids
                or (end not in junction_ids and end != outfall_id) or start == end
                or min(float(length), float(roughness), float(sections_by_link[key][1])) <= 0):
            raise ValueError(f"Invalid serialized SWMM conduit {key}")
    destinations = {c["subcatchment_id"]: c["outlet_node_id"] for c in cells}
    for key, row in indexed("[SUBCATCHMENTS]", destinations).items():
        if row[1] != destinations[key] or row[1] not in junction_ids:
            raise ValueError(f"Invalid SWMM subcatchment outlet {key}")


def build_model() -> dict:
    run_id = str(uuid4())
    folder = ROOT / "data/runs" / run_id
    with simulation_run(ROOT, "P5-preparation", MODEL_INPUTS, [folder/"models", folder/"metadata"],
                        [AREA_PATH, CONFIG_PATH], run_id=run_id):
        return prepare_model(folder)


def prepare_model(folder, routing_step=None, nodes_path=NODES_PATH, links_path=LINKS_PATH) -> dict:
    config = load_json(CONFIG_PATH)
    area = load_json(AREA_PATH)
    validate_configuration(config)
    max_step = config["routing"]["hydraulic_timestep_seconds"] if routing_step is None else routing_step
    if type(max_step) is not int or not 1 <= max_step <= config["routing"]["report_timestep_seconds"]:
        raise ValueError("Maximum routing step must be positive whole seconds within the reporting interval")
    model_path = folder / "models" / MODEL_PATH.name
    metadata_dir = folder / "metadata"
    metadata_dir.mkdir(parents=True, exist_ok=False)
    coverage_path = metadata_dir / COVERAGE_PATH.name
    mapping_path = metadata_dir / MAPPING_PATH.name
    if area.get("crs") != "EPSG:4326":
        raise ValueError("Canonical study area must remain EPSG:4326")
    node_collection, link_collection = load_json(nodes_path), load_json(links_path)
    audit = validate_collections(area, node_collection, link_collection)
    node_features, link_features = node_collection["features"], link_collection["features"]
    storm = parse_storm(STORM_PATH)
    nodes = {feature["properties"]["node_id"]: feature["properties"] | {"coordinates": feature["geometry"]["coordinates"], "geometry": feature["geometry"]} for feature in node_features}
    links = [feature["properties"] | {"coordinates": feature["geometry"]["coordinates"], "geometry": feature["geometry"]} for feature in link_features]
    node_ids = sorted(nodes)
    graph_components = audit["connected_components"]["members"]
    outfall_candidates = [node_id for node_id, node in nodes.items() if node.get("node_type") == "outfall" and node.get("status") == "outfall_candidate"]
    if outfall_candidates != [config["model_assumptions"]["benchmark_outfall_candidate_id"]]:
        raise ValueError(f"Expected exactly one P4 outfall candidate, found {outfall_candidates}")
    outfall_id = outfall_candidates[0]
    if outfall_id not in audit["degree_one_nodes"]:
        raise ValueError("Benchmark free boundary must be a terminal node")
    for node in nodes.values():
        if node.get("invert_elevation_m") is not None or node.get("capacity_m3s") is not None:
            raise ValueError(f"Review benchmark assumptions against hydraulic attributes at {node['node_id']}")
    for link in links:
        fields = ("slope", "width_m", "diameter_m", "capacity_m3s", "invert_elevation_m", "roughness_manning_n")
        if any(link.get(field) is not None for field in fields):
            raise ValueError(f"Review benchmark assumptions against hydraulic attributes on {link['link_id']}")
    component_by_node = {}
    assessments = []
    for index, component in enumerate(graph_components, start=1):
        component_id = f"component_{index:03d}"
        for node_id in component:
            component_by_node[node_id] = component_id
        component_links = [link for link in links if link["from_node"] in component and link["to_node"] in component]
        assessments.append(component_audit(component_id, component, component_links, nodes, outfall_id))
    simulated_assessments = [item for item in assessments if item["status"] == "simulated"]
    simulated_node_ids = sorted(node_id for item in simulated_assessments for node_id in item["node_ids"])
    simulated_link_ids = sorted(link_id for item in simulated_assessments for link_id in item["link_ids"])
    simulated_link_set = set(simulated_link_ids)
    simulated_links = [link for link in links if link["link_id"] in simulated_link_set]
    assumptions = config["model_assumptions"]
    if assumptions.get("source") != "model_assumption":
        raise ValueError("All P5 hydraulic defaults must be under source=model_assumption")
    invert_offset = float(assumptions["invert_offset_below_ground_m"])
    with rasterio.open(BUFFERED_TIF) as terrain:
        coordinates = [nodes[n]["coordinates"][:2] for n in simulated_node_ids]
        for node_id, sample in zip(simulated_node_ids, terrain.sample(coordinates, masked=True)):
            row, col = terrain.index(*nodes[node_id]["coordinates"][:2])
            if not (0 <= row < terrain.height and 0 <= col < terrain.width
                    and not sample.mask[0] and nodes[node_id].get("ground_elevation_m") == float(sample[0])):
                raise ValueError(f"P4 elevation for {node_id} disagrees with the buffered DEM. Regenerate P4 from the local inputs.")

    model_links = []
    direction_adjustments = []
    for link in sorted(simulated_links, key=lambda item: item["link_id"]):
        model_link = dict(link)
        if model_link["from_node"] == outfall_id and model_link["to_node"] != outfall_id:
            model_link["from_node"], model_link["to_node"] = model_link["to_node"], model_link["from_node"]
            direction_adjustments.append({"link_id": link["link_id"], "reason": "reversed so the P4 outfall candidate is the downstream terminal node", "source_direction": f"{link['from_node']}->{link['to_node']}", "model_direction": f"{model_link['from_node']}->{model_link['to_node']}", "source": "model_assumption"})
        model_links.append(model_link)
    model_link_by_id = {link["link_id"]: link for link in model_links}

    start_date, start_time = dt_parts(storm["records"][0]["timestamp"])
    end_date_time = datetime.fromisoformat(storm["records"][-1]["timestamp"].replace("Z", "+00:00")) + timedelta(seconds=float(storm["timestep_seconds"]))
    end_date, end_time = end_date_time.strftime("%m/%d/%Y"), end_date_time.strftime("%H:%M")
    junctions = [nodes[node_id] for node_id in simulated_node_ids if node_id != outfall_id]
    subcatchments, coverage, subcatchment_geojson = make_subcatchments(area, nodes, [node["node_id"] for node in junctions], assumptions, component_by_node)
    lines = [
        "; Neer Kawach P5 maximum defensible P4 network — generated, not observed BBMP infrastructure",
        "; All valid P4 linked components are retained; no inter-component links are fabricated.",
        "; Closed terminal junction boundaries and hydraulic parameters are model_assumption values.",
        "[TITLE]",
        ";;Bellandur prototype hydraulic simulation",
        "",
        "[OPTIONS]",
        "FLOW_UNITS CMS",
        "INFILTRATION HORTON",
        "FLOW_ROUTING DYNWAVE",
        f"START_DATE {start_date}",
        f"START_TIME {start_time}",
        f"REPORT_START_DATE {start_date}",
        f"REPORT_START_TIME {start_time}",
        f"END_DATE {end_date}",
        f"END_TIME {end_time}",
        "REPORT_STEP 00:05:00",
        f"WET_STEP {timedelta(seconds=config['routing']['hydraulic_timestep_seconds'])}",
        f"ROUTING_STEP {timedelta(seconds=max_step)}",
        "ALLOW_PONDING YES" if config["routing"]["allow_ponding"] else "ALLOW_PONDING NO",
        "",
        "[EVAPORATION]",
        "CONSTANT 0",
        "",
        "[RAINGAGES]",
        ";;Name Format Interval SCF Source",
        "GAGE1 INTENSITY 00:05 1.0 TIMESERIES SyntheticStorm",
        "",
        "[SUBCATCHMENTS]",
        ";;Name RainGage Outlet Area(ha) %Imperv Width(m) %Slope CurbLen SnowPack",
    ]
    for subcatchment in subcatchments:
        lines.append(f"{subcatchment['subcatchment_id']} GAGE1 {subcatchment['outlet_node_id']} {fmt(subcatchment['area_ha'])} {fmt(assumptions['impervious_percent'])} {fmt(assumptions['subcatchment_width_m'])} {fmt(assumptions['subcatchment_slope_percent'])} 0")
    lines.extend(["", "[SUBAREAS]", ";;Subcatchment N-Imperv N-Perv S-Imperv S-Perv PctZero RouteTo PctRouted"])
    for subcatchment in subcatchments:
        lines.append(f"{subcatchment['subcatchment_id']} {fmt(assumptions['impervious_roughness_n'])} {fmt(assumptions['pervious_roughness_n'])} {fmt(assumptions['impervious_storage_mm'])} {fmt(assumptions['pervious_storage_mm'])} {fmt(assumptions['percent_zero_impervious'])} OUTLET 100")
    dry_time_days = hours_to_days(assumptions["horton_dry_time_hours"])
    lines.extend(["", "[INFILTRATION]", ";;Subcatchment MaxRate MinRate Decay DryTime(days) MaxInfil"])
    for subcatchment in subcatchments:
        lines.append(f"{subcatchment['subcatchment_id']} {fmt(assumptions['horton_max_rate_mm_per_hour'])} {fmt(assumptions['horton_min_rate_mm_per_hour'])} {fmt(assumptions['horton_decay_per_hour'])} {fmt(dry_time_days)}")
    lines.extend(["", "[JUNCTIONS]", ";;Name Elevation Ymax Y0 Ysur Apond"])
    for node in junctions:
        invert = float(node["ground_elevation_m"]) - invert_offset
        lines.append(f"{node['node_id']} {fmt(invert)} {fmt(assumptions['junction_max_depth_m'])} {fmt(assumptions['junction_initial_depth_m'])} {fmt(assumptions['junction_surcharge_depth_m'])} {fmt(assumptions['junction_ponded_area_m2'])}")
    outfall = nodes[outfall_id]
    outfall_invert = float(outfall["ground_elevation_m"]) - invert_offset
    lines.extend(["", ";; Synthetic benchmark FREE boundary; receiving water unknown", "[OUTFALLS]", ";;Name Elevation Type Gated", f"{outfall_id} {fmt(outfall_invert)} {assumptions['outfall_type']} {assumptions['outfall_flap_gate']}", "", ";; Components without a verified outfall use closed terminal junctions; no SWMM outfall is fabricated.", "[CONDUITS]", ";;Name FromNode ToNode Length Roughness InOffset OutOffset InitFlow MaxFlow"])
    for link in model_links:
        lines.append(f"{link['link_id']} {link['from_node']} {link['to_node']} {fmt(link['length_m'])} {fmt(assumptions['conduit_roughness_manning_n'])} {fmt(assumptions['conduit_inlet_offset_m'])} {fmt(assumptions['conduit_outlet_offset_m'])} {fmt(assumptions['initial_link_flow_cms'])} 0")
    lines.extend(["", "[XSECTIONS]", ";;Link Shape Geom1 Geom2 Geom3 Geom4 Barrels"])
    for link in model_links:
        lines.append(f"{link['link_id']} {assumptions['conduit_shape']} {fmt(assumptions['conduit_diameter_m'])} 0 0 0 1")
    lines.extend(["", "[TIMESERIES]", ";;Name Date Time Value"])
    for record in storm["records"]:
        date, time = dt_parts(record["timestamp"])
        intensity = float(record["rainfall_mm"]) / (float(storm["timestep_seconds"]) / 3600.0)
        lines.append(f"SyntheticStorm {date} {time} {fmt(intensity)}")
    lines.extend(["", "[COORDINATES]", ";;Node X-Coord Y-Coord"])
    for node in sorted([nodes[node_id] for node_id in simulated_node_ids], key=lambda item: item["node_id"]):
        coordinates = node["coordinates"]
        lines.append(f"{node['node_id']} {fmt(coordinates[0])} {fmt(coordinates[1])}")
    lines.extend(["", "[REPORT]", "INPUT YES", "CONTROLS NO", "SUBCATCHMENTS ALL", "NODES ALL", "LINKS ALL", "", "[TAGS]", ";;ObjectType ObjectID Tag"])
    for item in simulated_assessments:
        lines.append(f"; component {item['component_id']} boundary={item['boundary_type']} nodes={','.join(item['boundary_node_ids'])}")
    for node in sorted([nodes[node_id] for node_id in simulated_node_ids], key=lambda item: item["node_id"]):
        lines.append(f"NODE {node['node_id']} p4_{component_by_node[node['node_id']]}")
    for link in model_links:
        lines.append(f"LINK {link['link_id']} p4_{component_by_node[link['from_node']]}")
    lines.append("")
    validate_model_rows(lines, {n["node_id"] for n in junctions}, outfall_id, model_link_by_id, subcatchments)
    model_path.parent.mkdir(parents=True, exist_ok=False)
    model_path.write_text("\n".join(lines), encoding="utf-8")
    coverage["processing_date_utc"] = datetime.now(timezone.utc).isoformat()
    coverage["model_file"] = str(model_path.relative_to(ROOT)).replace("\\", "/")
    storm_total_mm = sum(float(record["rainfall_mm"]) for record in storm["records"])
    coverage["rainfall_validation"] = {
        "source": storm["source"],
        "total_rainfall_mm": storm_total_mm,
        "expected_rainfall_volume_m3": storm_total_mm
        / 1000.0
        * float(coverage["modeled_subcatchment_area_m2"]),
        "actual_swmm_rainfall_volume_m3": None,
        "difference_m3": None,
        "difference_is_report_rounding": None,
        "note": "The authoritative SWMM report value is written by scripts/data/run_swmm.py.",
    }
    coverage_path.write_text(json.dumps(coverage, indent=2) + "\n", encoding="utf-8")
    (metadata_dir / SUBCATCHMENT_GEOJSON_PATH.name).write_text(json.dumps(subcatchment_geojson, indent=2) + "\n", encoding="utf-8")

    mapping_nodes = []
    excluded_nodes = []
    assessment_by_id = {item["component_id"]: item for item in assessments}
    for node_id in node_ids:
        node = nodes[node_id]
        component_id = component_by_node[node_id]
        assessment = assessment_by_id[component_id]
        if assessment["status"] == "simulated":
            mapping_nodes.append({"p4_id": node_id, "swmm_id": node_id, "source": node.get("source"), "component_id": component_id, "feature_type": "outfall" if node_id == outfall_id else "junction", "status": "mapped", "ground_elevation_m": node.get("ground_elevation_m"), "ground_elevation_source": "P4 DEM-sampled", "invert_elevation_m": float(node["ground_elevation_m"]) - invert_offset, "invert_elevation_source": "model_assumption", "invert_rule": "P4 ground_elevation_m minus configurable invert_offset_below_ground_m"})
        else:
            excluded_nodes.append({"p4_id": node_id, "swmm_id": None, "source": node.get("source"), "component_id": component_id, "feature_type": node.get("node_type"), "status": "excluded", "exclusion_reason": assessment["exclusion_reason"]})
    mapping_links = [{"p4_id": link["link_id"], "swmm_id": link["link_id"], "source": link.get("source"), "component_id": component_by_node[link["from_node"]], "feature_type": "conduit", "status": "mapped", "p4_from_node": link["from_node"], "p4_to_node": link["to_node"], "swmm_from_node": model_link_by_id[link["link_id"]]["from_node"], "swmm_to_node": model_link_by_id[link["link_id"]]["to_node"], "length_m": link.get("length_m"), "direction_source": link.get("direction_status")} for link in sorted(links, key=lambda item: item["link_id"])]
    mapping = {
        "p4_audit": audit,
        "hydraulic_parameters": assumptions,
        "receiving_water": None,
        "ground_elevation_dem": BUFFERED_TIF.relative_to(ROOT).as_posix(),
        "ground_elevation_dem_sha256": checksum(BUFFERED_TIF),
        "processing_script": SCRIPT_VERSION,
        "processing_date_utc": datetime.now(timezone.utc).isoformat(),
        "p4_totals": {"nodes": len(node_ids), "links": len(links), "components": len(graph_components)},
        "swmm_totals": {"nodes": len(mapping_nodes), "links": len(mapping_links), "outfalls": 1, "closed_terminal_component_boundaries": sum(item["boundary_type"] == "closed_terminal_junction" for item in simulated_assessments)},
        "node_mapping": {"mapped": mapping_nodes, "excluded": excluded_nodes},
        "link_mapping": {"mapped": mapping_links, "excluded": []},
        "coverage": {"mapped_p4_nodes": len(mapping_nodes), "excluded_p4_nodes": len(excluded_nodes), "mapped_p4_links": len(mapping_links), "excluded_p4_links": 0, "all_p4_features_accounted_for": len(mapping_nodes) + len(excluded_nodes) == len(node_ids) and len(mapping_links) == len(links)},
        "no_artificial_links": True,
    }
    for row in mapping_links:
        start, end = row["swmm_from_node"], row["swmm_to_node"]
        inlet = nodes[start]["ground_elevation_m"] - invert_offset + assumptions["conduit_inlet_offset_m"]
        outlet = nodes[end]["ground_elevation_m"] - invert_offset + assumptions["conduit_outlet_offset_m"]
        row.update(model_inlet_invert_m=inlet, model_outlet_invert_m=outlet,
                   model_slope_m_m=(inlet-outlet)/row["length_m"], hydraulic_source="model_assumption",
                   measured_conduit_slope_m_m=None)

    mapping_path.write_text(json.dumps(mapping, indent=2) + "\n", encoding="utf-8")
    assessment_payload = {
        "processing_script": SCRIPT_VERSION,
        "processing_date_utc": datetime.now(timezone.utc).isoformat(),
        "p4_totals": {"nodes": len(node_ids), "links": len(links), "components": len(graph_components)},
        "outfall_candidate": outfall_id,
        "maximum_routing_step_seconds": max_step,
        "simulated_component_ids": [item["component_id"] for item in simulated_assessments],
        "excluded_component_ids": [item["component_id"] for item in assessments if item["status"] == "excluded"],
        "simulated_node_ids": simulated_node_ids,
        "simulated_link_ids": simulated_link_ids,
        "simulated_totals": {"components": len(simulated_assessments), "nodes": len(simulated_node_ids), "links": len(simulated_link_ids)},
        "excluded_totals": {"components": len(assessments) - len(simulated_assessments), "nodes": len(excluded_nodes), "links": 0},
        "boundary_totals": {"verified_outfalls": 0, "assumed_free_outfalls": 1, "closed_terminal_component_boundaries": sum(item["boundary_type"] == "closed_terminal_junction" for item in simulated_assessments), "closed_terminal_nodes": sum(len(item["boundary_node_ids"]) for item in simulated_assessments if item["boundary_type"] == "closed_terminal_junction")},
        "components": assessments,
        "direction_adjustments": direction_adjustments,
        "mapping": {"junction": "SWMM JUNCTIONS", "outfall_candidate": "SWMM OUTFALLS", "drainage_link": "SWMM CONDUITS + XSECTIONS", "closed_terminal_component": "SWMM junctions with no fabricated outfall; boundary is model_assumption", "terrain_inferred_inlet_candidates": "excluded until a verified association/coupling stage"},
        "exclusion_policy": "All valid P4 linked components are simulated. A P4 component is excluded only when it has no usable link or invalid geometry/topology; isolated terrain candidates are not converted into hydraulic infrastructure.",
        "model_file": str(model_path.relative_to(ROOT)).replace("\\", "/"),
        "mapping_file": str(mapping_path.relative_to(ROOT)).replace("\\", "/"),
        "subcatchment_coverage_file": str(coverage_path.relative_to(ROOT)).replace("\\", "/"),
        "assumption_source": "model_assumption",
    }
    (metadata_dir / METADATA_PATH.name).write_text(json.dumps(assessment_payload, indent=2) + "\n", encoding="utf-8")
    return assessment_payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(build_model(), indent=2))


if __name__ == "__main__":
    main()
