# Phase 4 passability and flood-aware routing

See [Task 4.5 route validation and Bellandur baseline comparisons](phase-4-task-4.5.md) for the independent route verifier, multi-corridor historical/synthetic comparison matrix, and targeted regression coverage.

## Architecture

```text
Task 4.2 impact run
  segment_event.geojson + segment_timeseries.csv + network_summary.json
      ↓  scripts/data/road_passability.py
Task 4.3 passability run
  passability/segment_event.geojson + passability/timeseries.csv + passability/summary.json
      ↓  select event envelope or exact saved sample and join directed edge IDs
P8 GraphML + scripts/data/route_flood_safe.py + scripts/data/passability_routing.py
      ↓  existing snapping, directed Dijkstra search and geometry assembly
Task 4.4 route run
  route/comparison.json + route/paths.geojson
```

Each execution publishes to a fresh `data/runs/<UUID>/` directory with a `manifest.json`. The manifest records execution time in UTC, software, code hashes, configuration, parent runs, input and output checksums. The project keeps generated data in Git-ignored local storage.

## Task 4.3 assessment

The passability reader checks the successful Task 4.2 run and its attested products. It retains the original physical segment ID, OSM way ID, attributes, WGS84 geometry, directed edge IDs and endpoint nodes in the event GeoJSON. Temporal CSV rows join to these features by segment ID. Each classification records the decision criterion, policy-file digest, impact exceedance threshold, source run IDs, upstream event ID where available and assessment timestamp. The digest identifies the exact thresholds in the summary and manifest.

| Decision, in evaluation order | Default criteria |
|---|---|
| Unknown exposure | Explicit unknown exposure, missing required spatial measurements or zero valid coverage. |
| Impassable | Known peak depth ≥ 0.30 m, affected proportion ≥ configured minimum and known wet seconds ≥ configured minimum. Both minima default to zero. A partial segment can qualify when its measured lower bounds already meet all three criteria. Missing duration yields Unknown when required for this decision. |
| Unknown coverage | All remaining partially covered segments. |
| Restricted | Full coverage and either peak depth ≥ 0.05 m or a positive proportion reaching the upstream Task 4.2 flooding threshold. |
| Passable | Full coverage and exposure below the preceding criteria. Valid zero depth qualifies. |

The prototype depth thresholds come from the existing P8 routing configuration. Zero proportion and duration minima disable the corresponding optional gates. Custom values are scenario assumptions. Pass `--config <file>` to the assessment command with a copy of the passability configuration. [Passability defaults](../config/road_passability.json) · [P8 threshold source](../config/routing.json)

For a frame, depth and affected fraction come from that frame alone. Wet duration sums the represented wet intervals elapsed by its label. An interval-opening label excludes its current interval, an interval-end label includes it, and terminal settlement adds zero seconds. Cumulative wet duration can include separated wet intervals. For the event envelope, peak depth and affected fraction come from the cellwise maxima and duration comes from the event wet-duration total. These quantities can peak at different times. The event assessment timestamp is the last saved sample. Relative model clocks retain their original labels.

The summary reports the count and entire projected length of physical segments in each class for the event and every saved sample. A class total includes the full length of the classified segments. The separate flooded-length field measures only affected pieces. Each physical segment contributes once even when it has two travel directions.

## Task 4.4 routing

The existing P8 CLI accepts `--passability-run <UUID>` together with `--timestamp <exact-label>` or `--event-maximum`. It checks the current graph against the graph checksum inherited from Task 4.1, then verifies the segment-to-edge join, way IDs and directed endpoints. Both route searches use the original graph and P8 snap tolerance. Baseline cost equals P8 edge length. The flood-aware search uses the selected classification throughout the journey.

| Segment assessment | Flood-aware edge cost under the default policy |
|---|---|
| Passable | P8 edge length in metres. |
| Restricted | Length × (1 + 10 × max(peak depth / impassable depth threshold, affected proportion)). A policy override can exclude restricted edges. |
| Impassable | Excluded. |
| Unknown | Excluded. The explicit `penalize` policy can admit an unknown edge at a configurable multiplier, default 11. The returned path retains Unknown status and a warning. |

The cost unit is equivalent metres. The restricted penalty factor inherits P8's provisional factor of 10. The optional unknown multiplier is one plus that factor. Pass a copy of the routing policy with `--policy <file>` to override these settings. [Routing policy](../config/passability_routing.json)

The comparison JSON contains both paths, their ordered physical segment and directed edge IDs, endpoints, per-edge coverage, depth, wet length, affected proportion, duration, classification and criterion. It reports graph distance, modeled cost, maximum known depth, total known flooded length, route classification and warnings. Impassable takes precedence in a baseline path, followed by Unknown, Restricted and Passable. The GeoJSON exports oriented path geometry with corresponding edge and segment IDs. An unreachable directed destination yields `no_route`. An origin and destination connected only through excluded edges yield `no_flood_aware_route` with the baseline retained. If both points snap to one node, the comparison has zero travel distance, empty edge lists and a point geometry.

## Scientific interpretation

These are provisional model-based assessments of 30 m simulated surface-water exposure. Road-deck elevations, vehicle capability, field closures and current traffic conditions are unavailable. P8 distances use geographic polyline lengths and exclude snap offsets. Flooded lengths use the Task 4.2 projected centreline measurements. A frame freezes conditions at one sample and the event envelope combines exposure over the event. Neither supplies a forecast along a vehicle's travel time. The model has no event-matched field validation of road passability.

## Published benchmark runs

The six assessments cover 1,445 physical road segments, 2,833 directed edges and 724 saved frames. Together they contain 1,046,180 segment-frame records and 8,670 event classifications. All benchmark segments had complete spatial coverage. Controlled fixtures exercise partial and unknown coverage.

| Forcing and source | Passable | Restricted | Impassable | Unknown | Task 4.3 products | Task 4.4 event-envelope products |
|---|---:|---:|---:|---:|---|---|
| Synthetic P3 | 1,217 | 112 | 116 | 0 | [Classification](../data/runs/9ec0e7f7-3456-47b9-9c7e-4fbe3ce40daf/passability/segment_event.geojson) · [Summary](../data/runs/9ec0e7f7-3456-47b9-9c7e-4fbe3ce40daf/passability/summary.json) · [Manifest](../data/runs/9ec0e7f7-3456-47b9-9c7e-4fbe3ce40daf/manifest.json) | [Comparison](../data/runs/9c72be58-b0b2-4b4f-acd4-172c254c8ac9/route/comparison.json) · [Geometry](../data/runs/9c72be58-b0b2-4b4f-acd4-172c254c8ac9/route/paths.geojson) · [Manifest](../data/runs/9c72be58-b0b2-4b4f-acd4-172c254c8ac9/manifest.json) |
| Synthetic P6 verified-only | 1,217 | 112 | 116 | 0 | [Classification](../data/runs/03e3fc67-7ac6-42c0-8f04-8938e1546911/passability/segment_event.geojson) · [Summary](../data/runs/03e3fc67-7ac6-42c0-8f04-8938e1546911/passability/summary.json) · [Manifest](../data/runs/03e3fc67-7ac6-42c0-8f04-8938e1546911/manifest.json) | [Comparison](../data/runs/cfae710f-698f-433d-b173-f1d4df683868/route/comparison.json) · [Geometry](../data/runs/cfae710f-698f-433d-b173-f1d4df683868/route/paths.geojson) · [Manifest](../data/runs/cfae710f-698f-433d-b173-f1d4df683868/manifest.json) |
| Synthetic P6 provisional | 1,217 | 113 | 115 | 0 | [Classification](../data/runs/2a89b81d-db40-40c2-b9bc-2dfa84d206e5/passability/segment_event.geojson) · [Summary](../data/runs/2a89b81d-db40-40c2-b9bc-2dfa84d206e5/passability/summary.json) · [Manifest](../data/runs/2a89b81d-db40-40c2-b9bc-2dfa84d206e5/manifest.json) | [Comparison](../data/runs/771d3c09-032b-4786-8ba5-940fe9d562f7/route/comparison.json) · [Geometry](../data/runs/771d3c09-032b-4786-8ba5-940fe9d562f7/route/paths.geojson) · [Manifest](../data/runs/771d3c09-032b-4786-8ba5-940fe9d562f7/manifest.json) |
| Historical P3 | 1,420 | 24 | 1 | 0 | [Classification](../data/runs/dcd903e3-d910-45ce-9203-32b365be5581/passability/segment_event.geojson) · [Summary](../data/runs/dcd903e3-d910-45ce-9203-32b365be5581/passability/summary.json) · [Manifest](../data/runs/dcd903e3-d910-45ce-9203-32b365be5581/manifest.json) | [Comparison](../data/runs/a6b4967d-dd48-4985-a45a-3ba623cd3e1b/route/comparison.json) · [Geometry](../data/runs/a6b4967d-dd48-4985-a45a-3ba623cd3e1b/route/paths.geojson) · [Manifest](../data/runs/a6b4967d-dd48-4985-a45a-3ba623cd3e1b/manifest.json) |
| Historical P6 verified-only | 1,420 | 24 | 1 | 0 | [Classification](../data/runs/0b96b836-adcb-4c31-8df7-310926ae6189/passability/segment_event.geojson) · [Summary](../data/runs/0b96b836-adcb-4c31-8df7-310926ae6189/passability/summary.json) · [Manifest](../data/runs/0b96b836-adcb-4c31-8df7-310926ae6189/manifest.json) | [Comparison](../data/runs/f6c65d60-82b5-4481-a8de-2e1dab530e74/route/comparison.json) · [Geometry](../data/runs/f6c65d60-82b5-4481-a8de-2e1dab530e74/route/paths.geojson) · [Manifest](../data/runs/f6c65d60-82b5-4481-a8de-2e1dab530e74/manifest.json) |
| Historical P6 provisional | 1,420 | 25 | 0 | 0 | [Classification](../data/runs/994f9aae-e3e7-4f30-a623-9dd2b0eb273a/passability/segment_event.geojson) · [Summary](../data/runs/994f9aae-e3e7-4f30-a623-9dd2b0eb273a/passability/summary.json) · [Manifest](../data/runs/994f9aae-e3e7-4f30-a623-9dd2b0eb273a/manifest.json) | [Comparison](../data/runs/f130a2c5-ddfb-400a-8ef3-b7b5e5b85db6/route/comparison.json) · [Geometry](../data/runs/f130a2c5-ddfb-400a-8ef3-b7b5e5b85db6/route/paths.geojson) · [Manifest](../data/runs/f130a2c5-ddfb-400a-8ef3-b7b5e5b85db6/manifest.json) |

For the frame comparison at `2026-01-01T00:50:00Z` in synthetic verified-only P6, the request uses the OD coordinates documented in P8. The origin snaps to node 263870522 at zero offset. The destination snaps to node 7331214986 at 92.09 m. Both paths contain restricted segments. Baseline has 95 directed edges and the flood-aware route has 97. The distance increases from 2,560.83 to 2,574.43 m and known flooded length falls from 205.90 to 175.90 m. Their maximum simulated depth is 0.2073 m. [Frame comparison](../data/runs/6b9746c8-a562-413e-88c2-a6096f0609b5/route/comparison.json) · [Geometry](../data/runs/6b9746c8-a562-413e-88c2-a6096f0609b5/route/paths.geojson) · [Manifest](../data/runs/6b9746c8-a562-413e-88c2-a6096f0609b5/manifest.json)

All seven baseline results matched the ordered edges and distance from the pre-change P8 engine at commit `1f4d0aa` with identical endpoints. The archived `bellandur_demo` JSON uses a different OD pair. The output audit verified input and product hashes of the six assessment and seven route runs, recounted every frame's classifications and checked each selected flood-aware path against the default exclusions.

## Reproduction

Run from the repository root in PowerShell. The inputs are the six final Task 4.2 impact runs. The first loop publishes all assessments before the route comparisons begin.

```powershell
$py = 'C:/Users/jxtro/AppData/Local/Programs/Python/Python313/python.exe'
$impactRuns = @('130e5b73-e276-4e8e-bda8-d04e6515dd5a','0c04cda0-cbb2-48e4-a8ad-460390d04ec4','5f546657-000a-40dd-852e-c867438fa5ff','ed020c02-7c89-4b2f-a7b7-c921a71a1429','ab05d0c1-e98d-4569-b4df-3784a3ad6f0d','3744332b-e596-4623-bcc9-d4286638e1b4')
$passRuns = foreach ($impact in $impactRuns) {
    $response = & $py scripts/data/road_passability.py --impact-run $impact
    if ($LASTEXITCODE) { throw "Assessment failed for $impact" }
    ($response | ConvertFrom-Json).passability_run
}
foreach ($pass in $passRuns) {
    $response = & $py scripts/data/route_flood_safe.py --passability-run $pass --event-maximum --origin-lat 12.9251483 --origin-lon 77.6644403 --destination-lat 12.9407548 --destination-lon 77.6572335
    if ($LASTEXITCODE) { throw "Route failed for $pass" }
    [PSCustomObject]@{passability=$pass; route=($response | ConvertFrom-Json).route_run} | ConvertTo-Json -Compress
}
& $py scripts/data/route_flood_safe.py --passability-run $passRuns[1] --timestamp 2026-01-01T00:50:00Z --origin-lat 12.9251483 --origin-lon 77.6644403 --destination-lat 12.9407548 --destination-lon 77.6572335
```

## Verification commands

| Check | Result |
|---|---|
| P1 input validation | 9 checks passed. |
| Independent P7 verification | 724 saved states and 1,514 published outputs verified across six simulations. |
| Task 4.3 and 4.4 controlled tests | 19 passed, including replay of both product types, in 13.16 s. |
| Full data suite including Tasks 4.1 and 4.2 | 279 passed in 99.66 s with 383 affine pending-deprecation warnings. |
| Backend regression suite | 55 passed in 4.84 s. |

The pytest runs had zero failures and zero skips.

Run the data tests from the repository root. Run the backend suite from `backend/` to exercise the API consumers of the original P8 engine.

```powershell
$py = 'C:/Users/jxtro/AppData/Local/Programs/Python/Python313/python.exe'
& $py scripts/validate_p1.py
& $py scripts/data/verify_inundation.py 0a912cc0-a53e-4cfc-8469-3efca5be5448 09daafdb-d130-47a9-86c7-ee07b287432c bedd0401-8425-4ce2-8739-e8836355ea42 4c1b9a21-d37f-4731-95ad-4e2a9cc8dc48 19f86c6c-c301-46ff-a68b-387d9bdae717 3aa4570b-640d-4685-89ed-31209ae19530
& $py -m pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/task43-44-final-focused scripts/data/test_road_passability.py scripts/data/test_passability_routing.py
& $py -m pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/task43-44-data scripts/data
Push-Location backend
& $py -m pytest -q -rs --tb=short -p no:cacheprovider --basetemp=../data/tmp/task44-backend tests
Pop-Location
```
