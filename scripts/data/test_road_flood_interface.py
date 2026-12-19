"""Known cell crossings and checks against real P7/P8 file formats."""
import csv
import math
from pathlib import Path
import sys

import pytest
import rasterio
from rasterio.transform import Affine
from rasterio.warp import transform

import generate_inundation as p7
import road_flood_interface as spatial
from coupling_inputs import load_json
from run_manifest import checksum
from test_inundation_runs import event, save

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acquire_osm_roads import build_geojson, graphml


@pytest.fixture
def network(event):
    root, _, p6 = event
    run = p7.run(p6)["run_id"]
    # Row zero has two valid cells then a NoData cell. The way continues beyond the grid.
    paths = [[(-15, -15), (75, -15), (120, -15)], [(100, -10), (110, -10)],
             [(65, -20), (75, -20)], [(40, -40), (50, -40)]]
    ways = []
    for i, points in enumerate(paths, 1):
        x, y = zip(*points)
        lon, lat = transform(32643, 4326, [788000+v for v in x], [1431700+v for v in y])
        ways.append(dict(id=i, nodes=list(range(10*i, 10*i+len(x))), tags=dict(highway="service"),
                         geometry=[dict(lon=a, lat=b) for a, b in zip(lon, lat)]))
    bbox = (-90, -180, 90, 180)
    roads = save(root/"roads/roads.geojson", build_geojson(ways, bbox))
    graph = roads.with_suffix(".graphml")
    graph.write_text(graphml(ways, bbox))
    save(roads.with_name("metadata.json"), dict(crs="EPSG:4326", source="synthetic test"))
    save(root/"config/routing.json", dict(source_road_graph="roads/roads.graphml", source_road_geojson="roads/roads.geojson",
                                          provenance=dict(road_graph_crs="EPSG:4326")))
    return root, run


def test_boundary_corner_and_repeated_chords():
    grid = Affine(10, 0, 0, 0, -10, 20)
    assert spatial.cell_lengths([(0,10), (20,10)], grid, (2,2)) == {(1,0):10, (1,1):10}
    assert spatial.cell_lengths([(20,20), (20,0)], grid, (2,2)) == {(None,None):20}
    diagonal = spatial.cell_lengths([(0,20), (20,0), (20,0), (0,20)], grid, (2,2))
    assert diagonal == pytest.approx({(0,0):20*math.sqrt(2), (1,1):20*math.sqrt(2)})
    with pytest.raises(ValueError, match="Zero-length"):
        spatial.cell_lengths([(0,0), (0,0)], grid, (2,2))


def test_rotated_non_square_cells():
    grid = Affine(0, 8, 12, 4, 0, 16)
    assert spatial.cell_lengths([(16,17), (16,23)], grid, (1,2)) == {(0,0):3, (0,1):3}


def test_spatial_products(network):
    root, run = network
    out = root/"data/runs"/spatial.integrate(root, run)
    features = load_json(out/"interface/segments.geojson")["features"]
    original = load_json(root/"roads/roads.geojson")["features"][0]
    assert len(features) == 5
    assert features[0]["geometry"]["coordinates"] == original["geometry"]["coordinates"][0]
    assert features[1]["geometry"]["coordinates"] == original["geometry"]["coordinates"][1]
    assert [e["edge_id"] for e in features[0]["properties"]["directed_edges"]] == ["1_0", "1_0_reverse"]
    with (out/"interface/intersections.csv").open() as f:
        rows = [r for r in csv.DictReader(f) if r["segment_id"] == "1_0"]
    weights = {(r["domain"], r["col"]):float(r["length_m"]) for r in rows}
    assert weights == pytest.approx({("outside",""):15, ("nodata","2"):15, ("valid","0"):30, ("valid","1"):30})
    manifest = load_json(out/"manifest.json")
    assert manifest["p7_run_id"] == run and manifest["grid"]["shape"] == [2,3]
    assert manifest["source_event"]["source_phase"] == "P6"


@pytest.mark.parametrize("fault", ["affine","crs","mask","units","timestamp","maximum","hash","failed","missing"])
def test_bad_event(network, fault):
    root, run = network
    base = root/"data/runs"/run
    manifest = load_json(base/"manifest.json")
    path = base/"inundation/rasters/depth_0000.tif"
    if fault in ("failed","missing"):
        if fault == "failed":
            manifest["status"] = "failed"
        else:
            manifest["outputs"] = [r for r in manifest["outputs"] if root/r["path"] != path]
    else:
        with rasterio.open(path, "r+") as ds:
            if fault == "affine":
                ds.transform = Affine.translation(1,0) * ds.transform
            elif fault == "crs":
                ds.crs = "EPSG:32743"
            elif fault in ("units","timestamp"):
                ds.update_tags(**{fault.upper():"wrong"})
            else:
                data = ds.read(1)
                data[0,0] = -9999 if fault == "mask" else 2
                ds.write(data, 1)
        if fault != "hash":
            next(r for r in manifest["outputs"] if root/r["path"] == path)["sha256"] = checksum(path)
    save(base/"manifest.json", manifest)
    with pytest.raises(ValueError):
        list(spatial.frame_values(spatial.load_event(root, run)))


@pytest.mark.parametrize("fault", ["moved", "missing", "short", "unsupported"])
def test_mismatched_road_source(network, fault):
    root, run = network
    path = root/"roads/roads.geojson"
    roads = load_json(path)
    way = roads["features"][0]
    if fault == "moved":
        way["geometry"]["coordinates"][0][0][0] += .01
    elif fault == "missing":
        way["geometry"] = None
    elif fault == "short":
        way["geometry"]["coordinates"][0].pop()
    else:
        way["geometry"]["type"] = "Polygon"
    save(path, roads)
    with pytest.raises(ValueError, match="geometry|polyline"):
        spatial.integrate(root, run)
