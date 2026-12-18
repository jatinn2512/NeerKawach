# Task 3.6 surface–drainage coupling verification

The follow-up investigation localizes the remaining continuity error and separates the effects of the two numerical options. [Final Task 3.6 report](phase-3-task-3.6-final.md)


**Verdict: PARTIAL.** The run-backed coupling, provenance controls, independent raster audit and exchange accounting are implemented. Both storms pass in verified-only mode. With provisional transfers enabled and inherited P5 settings, both pass at 30 s and 15 s. The historical 5 s run exceeds the original 1% continuity limit. The provisional hydraulic benchmark has unresolved timestep sensitivity.

## Mapping and execution

The earlier P6 read fixed-path P3 and P5 fixtures, applied a uniform storm and assigned all 15 terrain candidates a transfer rate. This implementation retains its adaptive SWMM stepping, funded reservations, per-node admission measurements, overflow integration and separate water budgets. It consumes P3's actual pre-routing excess at every cell and interval, pins the prepared P5 model and resolves the P4 snapshot that P5 validated. P6 writes a fresh UUID directory for every attempt.

P4 supplies 76 linked mapped nodes and 45 links, plus 15 isolated terrain candidates. A candidate matches a surface cell to a nearby mapped node by location. All 15 retain their terrain provenance, confidence, source geometry and original status. None has evidence of a physical inlet. The default mode therefore disables all exchange. The explicit benchmark activates the 14 junction matches. The outfall match remains inactive. The P5 model supplies assumed conduit dimensions, elevations and boundaries. P6 adds no network features.

At interval opening, each connection can reserve only the water in its cell, subject to its assumed inlet-rate limit, the modeled head at the receiving node and the unoccupied share of connected conduit storage. Shared receivers draw from a single node budget. Actual debits come from native SWMM volumes. Returned flooding, external flooding and unused reservations are accounted for separately. The historical event uses 228 relative 300 s steps with genuine MOSDAC-derived forcing. Absolute interval boundaries remain unknown. [Coupling contract, chronology and diagnostics](surface-drainage-coupling.md)

## Measured balances

Table values are m³ except for the routing step and percentage columns. **Returned** is modeled flooding credited back to eligible surface cells. **External flood** is flooding at receivers without an active association. **Residual** is the full coupled budget including initial and final drainage storage. The final column gives native continuity and the fraction of nonconverging SWMM steps. Each result links to its immutable manifest.

| Forcing | Mode / solver | Step s | Admitted | Returned | External flood | Outfall | Surface storage | Drain storage | Residual | Continuity % / nonconverging % | Result |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Synthetic | Verified / p5 | 30 | 0.000 | 0.000 | 0.000 | 0.000 | 264,750.642 | 0.050 | 0.000 | 0.000001 / 0.00 | [PASS](../data/runs/819c023c-4d0d-4e1f-8e1c-bfe0b85e1534/manifest.json) |
| Synthetic | Provisional / p5 | 30 | 3,043.109 | 58.419 | 374.509 | 464.026 | 261,765.951 | 2,119.836 | 26.370 | 0.866539 / 23.50 | [PASS](../data/runs/6843661b-45c5-4bbf-8aef-b6c716f185f2/manifest.json) |
| Synthetic | Provisional / p5 | 15 | 3,082.880 | 39.302 | 410.903 | 485.400 | 261,707.064 | 2,128.393 | 18.932 | 0.614080 / 13.25 | [PASS](../data/runs/ce3b1abc-9049-41c3-9565-4ad2e0cd4805/manifest.json) |
| Synthetic | Provisional / p5 | 5 | 3,148.075 | 47.274 | 434.090 | 500.815 | 261,649.841 | 2,147.999 | 17.946 | 0.570053 / 10.12 | [PASS](../data/runs/b29d3b37-98e1-4058-a19c-ee154c920816/manifest.json) |
| Synthetic | Provisional / tighter | 30 | 2,969.374 | 54.117 | 377.508 | 463.985 | 261,835.385 | 2,054.425 | 19.390 | 0.652986 / 5.88 | [PASS](../data/runs/4574a97b-15af-49dc-bae7-2f9f6dd8a85a/manifest.json) |
| Synthetic | Provisional / tighter | 15 | 3,007.269 | 32.917 | 411.931 | 485.364 | 261,776.290 | 2,065.817 | 11.290 | 0.375404 / 2.88 | [PASS](../data/runs/58e69b04-0321-4cf4-9e78-7bf99e8488f7/manifest.json) |
| Synthetic | Provisional / tighter | 5 | 3,128.858 | 45.712 | 435.246 | 500.693 | 261,667.496 | 2,139.211 | 8.046 | 0.257154 / 2.50 | [PASS](../data/runs/98d9b156-d832-4160-81bf-1b7f8a44ec01/manifest.json) |
| Historical | Verified / p5 | 30 | 0.000 | 0.000 | 0.000 | 0.000 | 18,315.330 | 0.050 | 0.000 | 0.000001 / 0.00 | [PASS](../data/runs/558dccfe-5dc8-4eaf-b3a7-643faa07e27f/manifest.json) |
| Historical | Provisional / p5 | 30 | 410.927 | 0.000 | 268.849 | 2.251 | 17,904.403 | 141.713 | -1.835 | -0.446570 / 0.09 | [PASS](../data/runs/b86d9de3-de5c-45d6-9cb1-f2e7cbf2d336/manifest.json) |
| Historical | Provisional / p5 | 15 | 411.393 | 0.000 | 271.381 | 2.248 | 17,903.937 | 141.802 | -3.988 | -0.969165 / 0.02 | [PASS](../data/runs/70bd45dc-3342-4003-b4c4-3fef52d302c6/manifest.json) |
| Historical | Provisional / p5 | 5 | 411.712 | 0.000 | 271.804 | 2.250 | 17,903.617 | 141.861 | -4.153 | -1.008600 / 0.01 | [FAIL](../data/runs/29ecba14-97e3-4b0b-ba54-b87090644a49/manifest.json) |
| Historical | Provisional / tighter | 30 | 410.927 | 0.000 | 272.649 | 2.231 | 17,904.403 | 141.695 | -5.599 | -1.362265 / 0.00 | [FAIL](../data/runs/cf7044c3-17a6-4f6d-82e0-6c1772ad0421/manifest.json) |
| Historical | Provisional / tighter | 15 | 411.393 | 0.000 | 272.325 | 2.243 | 17,903.937 | 141.797 | -4.922 | -1.196289 / 0.00 | [FAIL](../data/runs/45860597-0c32-4679-8fa9-128b33aaf8b0/manifest.json) |
| Historical | Provisional / tighter | 5 | 411.712 | 0.000 | 272.427 | 2.250 | 17,903.617 | 141.861 | -4.776 | -1.159801 / 0.00 | [FAIL](../data/runs/df379747-0398-4bef-872d-3e87fbde91b9/manifest.json) |

The verified-only runs retain 0.049987 m³ of native initial hydraulic storage at the end. Net generated inflow is zero. The engine reports its 0.000001% near-zero residual sentinel. The independent check compares all 12 synthetic and 228 historical surface frames with their standalone P3 counterparts, plus the final settlement frame. Each run preserves the 8,914 valid cells and 301 DEM NoData cells.

All 14 saved runs passed the independent file and exchange audit, including the four runs rejected by hydraulic continuity. Across 1,694 saved surface states, the largest individual surface-step residual was 8.185e-11 m³. The largest interval capture or overflow discrepancy was 1.705e-13 m³. The largest difference between whole-system closure and the reconstructed native drainage residual was 1.146e-10 m³. An earlier raster audit detected a depth of −1.65 × 10⁻²⁴ m from subtracting a fully reserved volume in depth units. The final implementation subtracts in volume units before converting the remainder to depth. All saved valid depths in these 14 runs are finite and nonnegative.

With inherited settings, synthetic admission changes from 3,043.109 to 3,148.075 m³ between 30 s and 5 s. Returned overflow changes from 58.419 to 47.274 m³ and reaches 39.302 m³ at 15 s. For the historical forcing, admission spans 410.927–411.712 m³ and mapped overflow is zero. Its 5 s gross residual of −4.153 m³ slightly exceeds 1% of the hydraulic volume. The coupled budget agrees with the native drainage residual. Tightening the head tolerance to 0.0001 m and raising the iteration limit to 50 reduced reported synthetic nonconvergence, but the historical residual exceeded the limit at all three steps. These attempts retain failed validation manifests and nonzero exit status. The default inherits P5 settings.

## Reproduction and automated checks

From the repository root in PowerShell, these commands reproduce the matrix. Each invocation produces a fresh run ID. The run summary, native report and binary, interval and cumulative budgets, transfer CSVs, depth rasters, assumptions and validation remain under that UUID. The verifier independently checks checksums, cellwise maxima, frame alignment and masks, capture bounds and measured net admission for both passing and failed runs.

```powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
$storms = 'd2e57949-2b1f-4ad4-b537-cc8abfdca24a','8330b12d-4da0-499c-8098-e63920c7764a'
$drains = [ordered]@{
    '30' = '7bceb050-e2ae-4409-a5fe-8387d9b9e932'
    '15' = 'cf05d6b6-e191-405e-b8bc-92c04873b9cb'
    '5'  = '99ee98a7-f9e6-472b-bd17-715672b2fa5d'
}
$ids = @()
foreach ($p3 in $storms) {
    foreach ($step in $drains.Keys) {
        foreach ($profile in 'p5','tighter') {
            $modes = @('provisional-benchmark')
            if ($profile -eq 'p5' -and $step -eq '30') { $modes += 'verified-only' }
            foreach ($mode in $modes) {
                $summary = & $py scripts/data/run_coupling.py --p3-run $p3 --p5-run $drains[$step] --mapping-mode $mode --solver-profile $profile
                $ids += ($summary | ConvertFrom-Json).run_id
            }
        }
    }
}
& $py scripts/data/verify_coupling.py @ids
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/task36-final-p6-suite scripts/data/test_coupling_runs.py scripts/data/test_coupling.py scripts/data/test_drainage_network.py scripts/data/test_swmm.py -q --tb=short
```

The serial P4/P5/P6 suite passed **73/73** in 20.42 s with two pending-deprecation warnings from affine transform multiplication. It exercised fresh P4 validation, P5 and P3 runs, both P6 mapping modes, the saved Phase 1 fixture, malformed mappings, changed hashes, missing runs, shared capacity, interval alignment, invalid fields, and native exchange settlement. An earlier simultaneous invocation encountered the repository's exclusive simulation lock. The reported suite ran after the simulation matrix finished.

## Files and scope

| File | Purpose |
|---|---|
| `scripts/data/surface_routing_core.py`, `run_surface_routing.py` | Emit interval excess from the existing P3 loss calculation and publish its grid, unit, mask, labels and run ID. |
| `scripts/data/coupling_inputs.py` | Resolve and checksum P3/P4/P5 artifacts and validate the runoff, grid and clock contract. |
| `scripts/data/run_coupling.py`, `config/coupling_model.json` | Gate provisional transfers, compute shared modeled capacity, settle actual fluxes, run the selected solver settings and publish diagnostics. |
| `scripts/data/test_coupling_runs.py`, `scripts/data/verify_coupling.py` | Exercise live coupling, rejection paths and numerical accounting, then independently verify saved results. |
| `docs/surface-drainage-coupling.md`, this report | Describe the current entry points, data contract, assumptions and measured results. |

Physical calibration would require evidence of actual inlet-to-drain connections, surveyed hydraulic attributes and event observations such as inflow, level or flood depth. The available historical rainfall cannot supply those measurements. Task 3.4 is complete. Task 3.5 retains its mapped-network and synthetic-benchmark completion verdict. Task 3.6 remains partial on numerical stability, Task 3.7 is pending, and Phase 3 remains open.
