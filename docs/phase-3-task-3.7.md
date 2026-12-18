# Task 3.7 flood evaluation and Phase 3 status

**Verdict: COMPLETE for numerical and spatial flood evaluation.** Six P7 runs processed the synthetic and historical storms from standalone P3, zero-inlet P6 and provisional P6. An independent audit verified all 724 saved states and the checksums of 1,514 outputs. The zero-inlet cases reproduced the corresponding P3 depth arrays exactly. Event-matched observations of flooding were unavailable for field validation.

## Event results

Each row covers the full valid 30 m source grid, including the processing buffer. The inundation threshold is 0.05 m and the hotspot threshold is 0.30 m. Peak simultaneous area is the largest area wet at one sample. Event footprint is the union over all samples. These provisional thresholds describe modeled depth. The P6 benchmark runs use inherited P5 settings at 30 s.

| Storm and source | Saved states | Peak depth m | Peak simultaneous area m² | Event footprint m² | Hotspot area m² | Longest estimated wet duration s |
|---|---:|---:|---:|---:|---:|---:|
| [Synthetic P3](../data/runs/0a912cc0-a53e-4cfc-8469-3efca5be5448/manifest.json) | 12 | 1.678244 | 1,104,300 | 1,206,900 | 297,900 | 3,300 |
| [Synthetic P6 verified-only](../data/runs/09daafdb-d130-47a9-86c7-ee07b287432c/manifest.json) | 13 | 1.678244 | 1,104,300 | 1,206,900 | 297,900 | 3,300 |
| [Synthetic P6 provisional](../data/runs/bedd0401-8425-4ce2-8739-e8836355ea42/manifest.json) | 13 | 1.608609 | 1,101,600 | 1,205,100 | 294,300 | 3,300 |
| [Historical P3](../data/runs/4c1b9a21-d37f-4731-95ad-4e2a9cc8dc48/manifest.json) | 228 | 0.572984 | 83,700 | 83,700 | 6,300 | 33,600 |
| [Historical P6 verified-only](../data/runs/19f86c6c-c301-46ff-a68b-387d9bdae717/manifest.json) | 229 | 0.572984 | 83,700 | 83,700 | 6,300 | 33,600 |
| [Historical P6 provisional](../data/runs/3aa4570b-640d-4685-89ed-31209ae19530/manifest.json) | 229 | 0.570483 | 82,800 | 82,800 | 4,500 | 33,600 |

For the historical event, the 14 hypothetical junction associations reduced the simulated footprint by one cell (900 m²). The verified-only case had seven deep-cell groups, and the provisional run had five. The deepest cell in both was row 26, column 36, centered at approximately 12.94090° N, 77.65709° E. These modeled differences depend on unverified inlets and hydraulic parameters. [Historical verified-only hotspot polygons](../data/runs/19f86c6c-c301-46ff-a68b-387d9bdae717/inundation/vectors/hotspots.geojson) · [Historical provisional hotspot polygons](../data/runs/3aa4570b-640d-4685-89ed-31209ae19530/inundation/vectors/hotspots.geojson)

## Implementation and interpretation

The existing inundation generator previously read a fixed, synthetic P6 directory and clipped products to the canonical bbox. The run-backed entry point reuses its raster, classification, vector and time-series writers. It accepts successful P3 and P6 UUIDs, checks parent identifiers and file digests and writes a fresh run directory. The archived products remain available to their existing service readers. The six event runs performed flood evaluation on the original 95 × 97 EPSG:32643 grid. They retained 8,914 valid cells and 301 NoData cells.

| Changed file | Contribution |
|---|---|
| `scripts/data/generate_inundation.py` | Per-frame depth, storage and area, event maximum and footprint, duration, first exceedance, depth classes, hotspot polygons and run manifests. |
| `scripts/data/inundation_inputs.py` | Validated P3/P6 inputs, temporal weights and labels, P6 mapping status, solver diagnostics and zero-inlet frame references. |
| `config/inundation.json` | Configurable provisional thresholds and explicit legacy-fixture sources. |
| `scripts/data/verify_inundation.py` | Independent reductions of source rasters, vector round trips, grid and mask checks, source-storage comparisons, file integrity and provenance. |
| `scripts/data/test_inundation_runs.py` | End-to-end known-answer P3/P6 fixtures and deliberate failure cases. |
| `docs/inundation-mapping.md` | Entry points, relative clock conventions, output interpretation and archive compatibility. |

Duration estimates credit the representative wet state once per 300 s runoff interval. The final P6 settlement can contribute to the footprint and first exceedance, with zero additional duration. First exceedance is the first saved wet sample in elapsed seconds. A valid never-wet cell stores −1; NoData has a separate mask and sentinel. P3 historical samples carry interval-end labels. P6 labels the same runoff interval at its opening. Its historical 2000 epoch is a SWMM clock convention. Repeated peak values are reported at the earliest matching saved float32 sample. An upstream internal float64 maximum can have a later timestamp. [Full product and clock contract](inundation-mapping.md)

## Verification and observations

- **Numerical verification.** A 2 × 3 synthetic fixture exercised an exact threshold tie at 0.125 m, wetting and recession, a never-wet cell and a NoData cell. Expected peak depth was 0.5 m, maximum simultaneous area 1,800 m², event footprint 2,700 m² and hotspot area 900 m². At both P3 and P6 entry points, the expected first-sample cells, durations and classes matched exactly. Tests also covered terminal-only wetting, corrupt files, wrong CRS or affine, shifted timestamps, incomplete events, non-finite or negative depth, changed masks, invalid thresholds, failed parents and false verified-mode claims.
- **Model consistency.** The independent verifier recomputed peak, wet union, class, first exceedance and duration from the upstream arrays. It reprojected the written polygons back to the source grid and compared their rasterized footprints at cell centers, including every timestamp and the deep-cell hotspots. Per-frame raster volumes matched the upstream float64 storage ledgers within the float32 rounding allowance. The largest absolute difference was **0.000270 m³** across the six event runs. The original surfaces, affine transforms and NoData masks were preserved. The P7 run sourced from a real failed P6 benchmark exited nonzero and retained a failed manifest. [Failed-source rejection](../data/runs/62443019-c1dd-40c5-9555-69ff1b38a757/manifest.json)
- **Field validation.** Local extent and water-depth validation directories contained README files only. The satellite archive supplies event rainfall. P3/P6 depth and extent products are simulations, and the application's report examples contain simulation summaries. No event-matched, georeferenced flood outline, depth measurement or waterlogging observation with usable coverage was found. Observed CSI/IoU, probability of detection, false alarm ratio and depth error therefore have no measured values. The numerical results above do not estimate forecast accuracy. [Extent inventory](../data/validation/flood_extent/README.md) · [Depth inventory](../data/validation/observations/depth/README.md)

## Reproduction

From the repository root in PowerShell, the commands below reproduce the six-event analysis, stored-product audit, regression suite and catchment assessment. Every new model execution prints a fresh UUID. The flood and upstream regression suite passed **89 tests** with 153 affine-transform pending-deprecation warnings. A compatibility run also processed an earlier, validated spatial P3 snapshot that predates the P6 runoff-excess interface. [Older-input compatibility run](../data/runs/4a7c57d7-2e82-4f48-b48d-2de9e374b14c/manifest.json)

```powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
$sources = @(
  'd2e57949-2b1f-4ad4-b537-cc8abfdca24a', '819c023c-4d0d-4e1f-8e1c-bfe0b85e1534',
  '3ba8aeda-42b2-4867-8974-7ae1656ea97a', '8330b12d-4da0-499c-8098-e63920c7764a',
  '558dccfe-5dc8-4eaf-b3a7-643faa07e27f', 'b86d9de3-de5c-45d6-9cb1-f2e7cbf2d336'
)
$ids = foreach ($id in $sources) {
    $row = & $py scripts/data/generate_inundation.py --source-run $id
    if ($LASTEXITCODE) { throw "P7 failed for $id" }
    ($row | ConvertFrom-Json).run_id
}
& $py scripts/data/verify_inundation.py @ids
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/task37-final-flood-tests scripts/data/test_inundation_runs.py scripts/data/test_inundation.py scripts/data/test_working_terrain.py scripts/data/test_surface_routing.py scripts/data/test_historical_p3_rainfall.py scripts/data/test_dem_registration.py scripts/data/test_water_budget.py -q --tb=short
& $py scripts/data/assess_catchments.py --terrain-metadata data/runs/8330b12d-4da0-499c-8098-e63920c7764a/terrain/terrain_hydrology.json
```

## Phase 3 status

| Task | Verdict | Verification basis |
|---|---|---|
| 3.1 | COMPLETE | Registered DEM, affine grid and terrain derivatives checked against the native source and projected raster. [Terrain verification](terrain-processing.md) |
| 3.2 | COMPLETE | Independent downhill-path and contributing-area checks partitioned all 8,914 valid cells. The fresh assessment identified 1,289 terrain terminals and zero confirmed physical outlets. [Catchment assessment](../data/runs/9cb146ee-6bf9-42e8-acd3-4eff26f3546f/assessment/catchments.json) |
| 3.3 | COMPLETE | Surface-routing tests covered dry recession, equilibrium, directional transfer, mass conservation, refinement, synthetic and historical replay. [P3 numerical verification](surface-routing.md) |
| 3.4 | COMPLETE | Soil provenance, accessible historical replay and spatial runoff budgets were verified under the user's Windows account. [Final report](phase-3-task-3.4-final.md) |
| 3.5 | COMPLETE | Validated mapped network and synthetic SWMM benchmark with explicit boundary and hydraulic assumptions. [P4/P5 verification](phase-3-task-3.4-3.5.md) |
| 3.6 | PARTIAL | Exchange accounting passed. Historical 5 s continuity and synthetic local nonconvergence remain unresolved. [Final hydraulic report](phase-3-task-3.6-final.md) |
| 3.7 | COMPLETE | Known-answer fixtures, source-grid and storage checks, paired P3/P6 comparison and six audited events. Field validation awaits independent observations. |

**Phase 3 remains open on Task 3.6.**
