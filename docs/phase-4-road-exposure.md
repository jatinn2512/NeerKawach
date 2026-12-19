# Phase 4 road exposure

Tasks 4.1 and 4.2 consume a successful run-backed P7 evaluation and the existing Bellandur P8 network. Both commands print a new UUID and publish under `data/runs/<UUID>/`. Run them from the repository root with the existing data-processing Python environment.

```powershell
$py = 'C:/Users/jxtro/AppData/Local/Programs/Python/Python313/python.exe'
$p7 = '09daafdb-d130-47a9-86c7-ee07b287432c'
$interface = (& $py scripts/data/road_flood_interface.py --p7-run $p7 | ConvertFrom-Json).interface_run
& $py scripts/data/road_flood_impact.py --interface-run $interface
```

## Task 4.1 spatial interface

The road source is © OpenStreetMap contributors, distributed under the ODbL. The P1 producer writes each clipped way to GeoJSON in EPSG:4326. Each line part has an existing GraphML segment ID, formed from the OSM way ID and zero-based segment index. The interface reads the network paths and declared graph CRS from the routing configuration, checks the road CRS against the road metadata, and joins both directions of a segment to its original coordinates using P8's 5 cm geometry tolerance. It retains each source vertex, way ID, OSM attribute, edge ID and source/target node ID. Missing, duplicate, ambiguous or mismatched graph geometry fails the join. [Road producer](../scripts/acquire_osm_roads.py) · [OpenStreetMap attribution](https://www.openstreetmap.org/copyright)

For analysis, vertices are projected into the P7 raster CRS. Each straight chord is split at every crossed row and column boundary. The midpoint **of each resulting piece** determines its cell. Projected piece lengths are converted to metres and summed by segment and cell. In pixel coordinates cell intervals include their lower index and exclude their upper index. A line lying exactly on an internal grid boundary belongs to the increasing-index side. A corner contact contributes zero length. Repeated traversals of a cell contribute their traveled lengths. The partition, including the portion outside the rectangular grid, must sum to the independently measured projected polyline length.

The interface checks the P7 manifest identity and success status, SHA-256 digests of consumed P7 products, provenance, validation result, sample labels, represented intervals, raster product tags and metre units. All depth products must share the projected CRS, affine, resolution, shape, extent and validity mask specified by the P7 grid contract. It compares the saved maximum against the cellwise maximum of the validated frames. Invalid depth on a valid cell or a changed frame mask fails the run. Valid zero, masked cells within the grid and length outside the grid remain distinguishable. [P7 product and clock contract](inundation-mapping.md)

| Interface file | Contents |
|---|---|
| `interface/segments.geojson` | One WGS84 feature per physical segment with original geometry, attributes, directed-edge mappings and projected length. |
| `interface/intersections.csv` | Segment ID, zero-based raster row and column, domain status and positive length in metres. Outside-grid rows have empty indices. |
| `manifest.json` | P7 and upstream simulation IDs, source event and clock, grid metadata, road-source hashes, code hashes and output hashes. |

## Task 4.2 impact metrics

The default settings come from the selected P7 manifest's configuration snapshot. For the six benchmark runs the inclusive inundation threshold was 0.05 m. The project-defined severity classes use lower bounds of 0, 0.05, 0.15 and 0.30 m for none, shallow, moderate and deep. They describe the highest simulated surface depth on the covered portion of a segment. To change the boundaries, pass `--config <path>` to the impact command with a copy of the P7 threshold configuration. The impact manifest records the applied values and override file checksum. [Project threshold definitions](../config/inundation.json)

| Metric or output | Interpretation |
|---|---|
| `road_impact/segment_timeseries.csv` | One row per physical segment and saved frame. The segment ID joins to the spatial attributes and geometry in the event GeoJSON. The depth product is relative to the source P7 run's `inundation/rasters/` directory. |
| `max_depth_m`, `mean_depth_m` | Largest depth on a positive-length valid piece and length-weighted mean across all valid pieces, including zero-depth pieces. Both are null for zero coverage. |
| `known_flooded_length_m` | Sum of the valid piece lengths with depth at or above the configured threshold. |
| `known_flooded_proportion`, `flooded_proportion_of_covered` | Known affected length divided by total length and by covered length, respectively. For partial coverage the first fraction is a lower bound on whole-segment exposure. |
| `coverage`, `flood_status` | Full or partial valid coverage, entirely outside, entirely NoData, or a mixture of outside and NoData with zero valid length. Any known exceedance establishes flooded status. A non-flooded classification requires full coverage below the threshold. |
| `road_impact/segment_event.csv` and `segment_event.geojson` | Per-segment measurements against the **cellwise event maximum**, plus valid, NoData and outside lengths, first wet sample, earliest peak-depth sample and estimated wet duration. The mean is the spatial average of cell maxima. Affected length is the union over time. Different pieces can flood at different times. |
| `known_flood_duration_s` | Sum of P7 represented seconds for samples with any known affected length. For partial coverage this is a lower bound. A terminal sample can establish a first exceedance while contributing zero seconds. |
| `road_impact/network_summary.json` | Physical network and coverage lengths, counts by coverage, status and known severity, and affected length for each sample and the event footprint. Reverse directions contribute once. |
| `manifest.json` | Input and product hashes, parent interface, P7 and upstream source identifiers, threshold provenance, code, environment and validation results. |

CSV empty fields and JSON nulls carry unavailable depths, fractions, durations and timestamps. A partially covered segment with valid subthreshold depths can have severity `none` on its covered portion and whole-segment flood status `unknown`. A synthetic event with no upstream event ID retains null and is identifiable by its source and P7 run IDs. Historical P3 relative labels and the historical P6 engine clock retain their upstream meanings.

The results describe simulated surface-water exposure along road centrelines at the source raster resolution. Road width, deck elevation, subcell depth variation and between-frame changes are unresolved. In particular, a bridge or tunnel tag supplies no measured vertical separation. The depth classes carry no field-validated road-safety interpretation. Historical rainfall supplies forcing for a simulation. It supplies no observed road depths or traffic conditions.

## Verification

The controlled end-to-end case contains a 90 m segment with 60 m of valid coverage, 15 m in a masked cell and 15 m outside the grid. Two 30 m pieces flood at different samples. The expected event-maximum affected length is 60 m, the maximum simultaneous length is 30 m, the event-maximum mean over covered length is 0.1875 m and the peak is 0.25 m. The two represented intervals give 600 s of known exposure. A repeated terminal state adds zero seconds. Independent tests cover unequal piece lengths, exact threshold ties and overrides, full valid zero, missing coverage, a boundary-aligned road, corner crossings, rotated cells, reverse edges, retained multipart-way coordinates and malformed input. Replaying both commands on the same source fixture must reproduce every data product's SHA-256 digest. Run UUIDs and manifest execution times identify each individual replay.

## Bellandur benchmark outputs

All six runs covered the complete 37,335.08 m physical road network. The 248 OSM ways contain 1,445 physical segments, represented by 2,833 directed edges and 1,405 nodes. Each P7 grid had 97 rows, 95 columns, 30 m cells in EPSG:32643, 8,914 valid cells and 301 NoData cells. The six datasets contain 8,670 segment-event records and 1,046,180 segment-frame records. Generated products follow the repository convention of local, Git-ignored run directories.

| P7 forcing and model | Frames | Segments ever flooded | Length ever flooded (m) | Largest simultaneous length (m) | Maximum depth on a road (m) | Local outputs |
|---|---:|---:|---:|---:|---:|---|
| Synthetic P3 | 12 | 228 | 3,878.88 | 3,584.92 | 1.33645 | [P7](../data/runs/0a912cc0-a53e-4cfc-8469-3efca5be5448/manifest.json) · [Interface](../data/runs/97c58684-f4e5-4c3b-b92e-39e36fac0eab/manifest.json) · [Road GeoJSON](../data/runs/130e5b73-e276-4e8e-bda8-d04e6515dd5a/road_impact/segment_event.geojson) · [Summary](../data/runs/130e5b73-e276-4e8e-bda8-d04e6515dd5a/road_impact/network_summary.json) |
| Synthetic P6 verified-only | 13 | 228 | 3,878.88 | 3,584.92 | 1.33645 | [P7](../data/runs/09daafdb-d130-47a9-86c7-ee07b287432c/manifest.json) · [Interface](../data/runs/f38800d8-63b0-410a-9d35-19b515cb4296/manifest.json) · [Road GeoJSON](../data/runs/0c04cda0-cbb2-48e4-a8ad-460390d04ec4/road_impact/segment_event.geojson) · [Summary](../data/runs/0c04cda0-cbb2-48e4-a8ad-460390d04ec4/road_impact/network_summary.json) |
| Synthetic P6 provisional | 13 | 228 | 3,878.88 | 3,584.92 | 1.32812 | [P7](../data/runs/bedd0401-8425-4ce2-8739-e8836355ea42/manifest.json) · [Interface](../data/runs/40d1b10d-8e5f-46d4-ac01-24d0e134b6be/manifest.json) · [Road GeoJSON](../data/runs/5f546657-000a-40dd-852e-c867438fa5ff/road_impact/segment_event.geojson) · [Summary](../data/runs/5f546657-000a-40dd-852e-c867438fa5ff/road_impact/network_summary.json) |
| Historical P3 | 228 | 25 | 348.20 | 348.20 | 0.31763 | [P7](../data/runs/4c1b9a21-d37f-4731-95ad-4e2a9cc8dc48/manifest.json) · [Interface](../data/runs/bc6cc81e-cf2d-42f3-87ca-4173e7422eb2/manifest.json) · [Road GeoJSON](../data/runs/ed020c02-7c89-4b2f-a7b7-c921a71a1429/road_impact/segment_event.geojson) · [Summary](../data/runs/ed020c02-7c89-4b2f-a7b7-c921a71a1429/road_impact/network_summary.json) |
| Historical P6 verified-only | 229 | 25 | 348.20 | 348.20 | 0.31763 | [P7](../data/runs/19f86c6c-c301-46ff-a68b-387d9bdae717/manifest.json) · [Interface](../data/runs/04d031ca-b40e-404a-993c-f3d73af3a846/manifest.json) · [Road GeoJSON](../data/runs/ab05d0c1-e98d-4569-b4df-3784a3ad6f0d/road_impact/segment_event.geojson) · [Summary](../data/runs/ab05d0c1-e98d-4569-b4df-3784a3ad6f0d/road_impact/network_summary.json) |
| Historical P6 provisional | 229 | 25 | 348.20 | 348.20 | 0.28668 | [P7](../data/runs/3aa4570b-640d-4685-89ed-31209ae19530/manifest.json) · [Interface](../data/runs/291724ad-efd9-4cfd-95d2-954f4d744112/manifest.json) · [Road GeoJSON](../data/runs/3744332b-e596-4623-bcc9-d4286638e1b4/road_impact/segment_event.geojson) · [Summary](../data/runs/3744332b-e596-4623-bcc9-d4286638e1b4/road_impact/network_summary.json) |

The provisional historical P6 case had three moderate segments and zero deep segments. The historical P3 and verified-only P6 cases each had two moderate segments and one deep segment. All three had 22 shallow segments.

### Acceptance commands

Run from the repository root in PowerShell. The P1 validator passed all nine input checks. The independent P7 verifier checked 724 source states and 1,514 published outputs. The focused spatial-interface and impact suite passed 20 tests, including byte-identical replay of the synthetic products.

The final full data suite passed **260 tests** in 88.53 s with zero failures, zero skips and 347 affine pending-deprecation warnings. This includes the 240 existing tests and 20 new tests. The published-output audit passed for all six benchmark pairs.

```powershell
$py = 'C:/Users/jxtro/AppData/Local/Programs/Python/Python313/python.exe'
$p7Runs = @(
    '0a912cc0-a53e-4cfc-8469-3efca5be5448',
    '09daafdb-d130-47a9-86c7-ee07b287432c',
    'bedd0401-8425-4ce2-8739-e8836355ea42',
    '4c1b9a21-d37f-4731-95ad-4e2a9cc8dc48',
    '19f86c6c-c301-46ff-a68b-387d9bdae717',
    '3aa4570b-640d-4685-89ed-31209ae19530'
)
& $py scripts/validate_p1.py
& $py scripts/data/verify_inundation.py @p7Runs
& $py -m pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/phase4-focused-final scripts/data/test_road_flood_interface.py scripts/data/test_road_flood_impact.py
& $py -m pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/phase4-acceptance scripts/data
```

To regenerate the six pairs of datasets, use the following commands with the variables above. Each run creates a fresh directory.

```powershell
$interfaces = foreach ($p7 in $p7Runs) {
    $result = & $py scripts/data/road_flood_interface.py --p7-run $p7
    if ($LASTEXITCODE) { throw "Interface failed for $p7" }
    ($result | ConvertFrom-Json).interface_run
}
foreach ($interface in $interfaces) {
    $result = & $py scripts/data/road_flood_impact.py --interface-run $interface
    if ($LASTEXITCODE) { throw "Impact failed for $interface" }
    [PSCustomObject]@{interface=$interface; impact=($result | ConvertFrom-Json).impact_run} | ConvertTo-Json -Compress
}
```

The following read-only audit checks the published input and output digests, frame counts, fraction bounds and aggregate flooded lengths for the six fully covered Bellandur cases.

```powershell
$impactRuns = @(
    '130e5b73-e276-4e8e-bda8-d04e6515dd5a',
    '0c04cda0-cbb2-48e4-a8ad-460390d04ec4',
    '5f546657-000a-40dd-852e-c867438fa5ff',
    'ed020c02-7c89-4b2f-a7b7-c921a71a1429',
    'ab05d0c1-e98d-4569-b4df-3784a3ad6f0d',
    '3744332b-e596-4623-bcc9-d4286638e1b4'
)
@'
import csv, hashlib, json, math, sys
from collections import Counter
from pathlib import Path

base = Path("data/runs")
for run in sys.argv[1:]:
    folder = base / run
    parent = json.loads((folder / "manifest.json").read_text())["interface_run_id"]
    for current in (folder, base / parent):
        manifest = json.loads((current / "manifest.json").read_text())
        assert manifest["status"] == "succeeded"
        for item in manifest["inputs"] + manifest["outputs"]:
            with open(item["path"], "rb") as f:
                assert hashlib.file_digest(f, "sha256").hexdigest() == item["sha256"]
    out = folder / "road_impact"
    summary = json.loads((out / "network_summary.json").read_text())
    counts = Counter()
    with (out / "segment_timeseries.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            assert 0 <= float(row["known_flooded_proportion"]) <= 1
            counts[row["timestamp"]] += 1
    assert counts == {r["timestamp"]: summary["segment_count"] for r in summary["frames"]}
    with (out / "segment_event.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert len({r["segment_id"] for r in rows}) == len(rows) == summary["segment_count"]
    assert all(0 <= float(r["known_flooded_proportion"]) <= 1 for r in rows)
    union = math.fsum(float(r["known_flooded_length_m"]) for r in rows)
    peak = max(r["known_flooded_length_m"] for r in summary["frames"])
    assert math.isclose(union, summary["event_maximum"]["known_flooded_length_m"]) and peak <= union
    print(run, sum(counts.values()), summary["event_maximum"]["segments_by_flood_status"], union, peak)
'@ | & $py - @impactRuns
```
