# Task 3.6 production verification and terminal-storage investigation

This investigation records the earlier verdict that included nonzero benchmark stability. The subsequent operating-envelope assessment documents completion of the 15 s zero-transfer configuration and the outstanding benchmark failures. [Current Task 3.6 verdict](phase-3-task-3.6-operating-envelope.md)

**Task 3.6 remains PARTIAL.** The verified-only coupling qualifies for production with a 15 s maximum routing step. It reproduces the standalone P3 surface solution in both storms. The historical 5 s run with hypothetical junction transfers still fails the existing 1% hydraulic criterion. Independent, fixed-inflow replay locates the largest discrepancies inside the native hydraulic solution. This report updates the [eight controlled solves](phase-3-task-3.6-final.md) and the [original time-step comparison](phase-3-task-3.6.md).

## Independent historical water balance

The P4 network and P5 assessment retain 31 connected components with 76 modeled nodes and 45 links. Thirty components have closed terminal junctions and one contains the assumed free outfall. The 15 isolated terrain candidates carry no conduit geometry. P6 can activate 14 hypothetical matches to junctions at 13 distinct receivers. It excludes the outfall match. The archived 5 s INP has zero SWMM rainfall, zero evaporation, zero conduit offsets on the affected reaches and no ponding. All exchange volumes below are measured native lateral admissions. [P5 topology and boundary assessment](../data/runs/99ee98a7-f9e6-472b-bd17-715672b2fa5d/metadata/component_assessment.json) · [Derived SWMM input](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/input/bellandur_coupled_zero_rain.inp)

Each row balances opening node and conduit storage plus admitted water, less flooding, external discharge and closing node and conduit storage. All volumes are m³. Percentages in the last column use component admission. Native global continuity also includes initial storage in its denominator.

| Component | Opening storage | Admission | Flooding | Discharge | Closing storage | Residual | % of admission |
|---|---:|---:|---:|---:|---:|---:|---:|
| 001, six nodes and five links | 0.002161 | 18.562073 | 0 | 0 | 21.014715 | −2.450482 | −13.202 |
| 025, four nodes and three links | 0.000903 | 27.845544 | 0 | 0 | 29.340945 | −1.494498 | −5.367 |
| Entire drainage domain | 0.049987 | 411.712480 | 271.804253 | 2.249978 | 141.861272 | −4.153036 | −1.009 |

Together 001 and 025 contribute **−3.944980 m³**, 95.0% of the signed global discrepancy. The other 29 components contribute a net −0.208056 m³, including +0.595 m³ in 024, which accounts for all 271.804 m³ of flooding. SWMM reports **−1.008600%** before rounding. The coupled residual differs from the native residual by 4.1 × 10⁻¹¹ m³. Rounded hectare-metre report columns lose precision at these volumes. [Event ledger](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/results/coupling_water_balance.json) · [Native report](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/results/bellandur_coupled.rpt)

### Where storage accumulates

| Component | Only conduit with changing storage | Modeled upstream → downstream invert, m | Length, m | Peak upstream / downstream depth, m | Opening → closing conduit volume, m³ |
|---|---|---|---:|---|---|
| 001 | `drn_l_00029`, node 00010 → 00008 | 882 → 879 | 119.817903 | 0 / 0.457999 | 0.000391 → 21.012945 |
| 025 | `drn_l_00004`, node 00055 → 00056 | 879 → 875 | 81.277212 | 0 / 0.864925 | 0.000265 → 29.340307 |

Both lower ends filled below the crown of their modeled 1 m circular conduit and below their 2 m junction depth. The native report identifies node 00052 elsewhere as surcharged. In 001 and 025 the stored node volume and flooding were zero, and there was no external discharge. All companion links retained their opening volumes. Every saved flow sample on the two filling reaches was zero while their reported stored volume increased. This localizes the complete storage change to those reaches. [30 s node samples](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/results/swmm_node_timeseries.csv) · [30 s link samples](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/results/swmm_link_timeseries.csv)

EPA SWMM build 52004 classifies a conduit with a dry upstream end and downstream head below its upstream invert as `UP_DRY`. In this branch it sets the through-flow to zero and computes conduit volume from length times mean endpoint area. For nonsurcharged head updates it instead uses the flow-volume increment divided by an effective surface area. At the lower end that area uses the widths at the midpoint and lower end. [Flow classification](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dwflow.c#L341-L359) · [Native volume and flow](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dwflow.c#L142-L166) · [Effective surface area](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dwflow.c#L459-L475) · [Head update](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dynwave.c#L643-L655)

For reach length `L`, wet depth `y` and circular segment area `A(y)`, the reported volume is approximately `L A(y)/2`. Integrating the effective lower-end surface area with respect to depth gives `L [2 A(y/2) + A(y)]/4` when the other end stays dry. At the measured depths the second estimate minus the first gives −2.3814 and −1.4472 m³. This explains the sign and about 97% of their combined error. The calculation idealizes the dry-depth floor, tabulated cross section and time integration. The full residuals above come directly from simulation. The evidence identifies the numerical mechanism without identifying a real missing pipe or storage basin.

### When the discrepancy develops

The fixed-inflow control reproduced each component's measured admission in every interval and both final residuals. The table shows cumulative residual in m³ at elapsed time from the start of the MOSDAC replay. The run retains all 228 intervals for each component. Absolute storm interval bounds remain unknown. [456 component intervals](../data/runs/789a0fca-3b78-42b9-82d4-3eab8135e5e4/replay/intervals.csv)

| Elapsed h:mm | 08:30 | 09:00 | 10:30 | 12:00 | 14:30 | 16:30 | 19:00 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 001 | 0 | 0 | −0.139 | −0.593 | −1.403 | −2.450 | −2.450 |
| 025 | 0 | −0.242 | −0.965 | −1.949 | −1.517 | −1.494 | −1.494 |

The first interval error exceeding 10⁻⁶ m³ ended at 09:05 in 001 and 08:35 in 025. In the worst 001 interval, 14:25–14:30, 2.575578 m³ entered while storage rose 2.927608 m³. In the worst 025 interval, 10:30–10:35, 2.419687 m³ entered while storage rose 2.715908 m³. Component 025 partially recovered later in the event. End-of-event checks alone would miss its larger noon discrepancy.

## Attempted numerical correction

The native replay applied the archived rates at every receiving node with P3 disconnected. It then divided only the two implicated reaches into equal subreaches along their existing linear invert profile. The experiment preserved total length, end elevations, section, roughness and forcing. Internal numerical junctions had zero ponded area. All four runs reported zero flooding at internal vertices. Each run retained its own input, SWMM report, binary and interval ledger.

| Subreaches per selected link | Native continuity % | 001 residual m³ | 025 residual m³ | Evidence |
|---:|---:|---:|---:|---|
| 1, original input | −1.008600 | −2.450482 | −1.494498 | [Control](../data/runs/789a0fca-3b78-42b9-82d4-3eab8135e5e4/replay/summary.json) |
| 2 | −0.056721 | −1.361228 | +1.337691 | [Two reaches](../data/runs/7896cde5-05c7-42a4-8404-502cb8c58269/replay/summary.json) |
| 4 | +1.058262 | +0.599062 | +3.964102 | [Four reaches](../data/runs/cb512d5c-7909-46b7-b0fe-e73c3eca6aef/replay/summary.json) |
| 8 | +2.624186 | +0.218982 | +10.799656 | [Eight reaches](../data/runs/ff5d4b4f-06c3-4ec5-ba39-f03d655fdbd8/replay/summary.json) |

Two subreaches passed the whole-network criterion through cancellation. Further refinement failed to approach a stable answer. The production model therefore retains the original topology and geometry. The earlier eight controlled manifests and reports were also rechecked. At synthetic 30 s, inherited, iterations-only, head-only and combined controls gave 23.50%, 6.28%, 35.32% and 5.88% reported nonconvergence. At historical 5 s, changing 8 to 50 trials reduced reported nonconvergence from 0.01% to 0.00% and worsened continuity from −1.00860% to −1.15994%. Head tolerance alone produced −1.00846%, and both changes produced −1.15980%. The synthetic nonconvergence list is led by assumed outfall 00033. [Eight manifests, settings and measurements](phase-3-task-3.6-final.md)

A synthetic fixed-inflow control also reproduced +0.866539% routing continuity and the component residuals in a case with flooding. Its first replay exposed a discrepancy between the node flooding statistic and the native-step integration used by the P6 event ledger. The diagnostic now integrates the flooding rate over each adaptive step. The historical terminal components had zero flooding throughout. [Synthetic replay](../data/runs/dd30a7a2-7947-469e-a12d-2775cce0355e/replay/summary.json)

## Routing-step selection and before/after comparison

The following measurements use the inherited P5 solver in the 14-association benchmark. Comparing the six new runs with the archived runs at the same step and forcing gave **zero change** in unrounded continuity, reported nonconvergence, whole-system residual, admitted volume, returned flooding and outfall discharge. The columns below therefore give both before and after values. The implementation change makes local failures visible and gates production use. Runtime is elapsed wall time from each new manifest, including output generation and hashing, measured once on this machine.

| Event | Max step s | Admission m³ | SWMM continuity % | Nonconverging steps % | Whole residual m³ | Max interval exchange error m³ | Runtime s | New run |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Synthetic | 30 | 3,043.109 | +0.866539 | 23.50 | +26.370155 | 5.68 × 10⁻¹⁴ | 1.98 | [Diagnostic](../data/runs/926b9b58-3541-4246-aca1-a8724833007c/manifest.json) |
| Synthetic | 15 | 3,082.880 | +0.614080 | 13.25 | +18.931672 | 5.68 × 10⁻¹⁴ | 1.88 | [Diagnostic](../data/runs/e5be402a-477c-4d36-8df3-30744f7fc856/manifest.json) |
| Synthetic | 5 | 3,148.075 | +0.570053 | 10.12 | +17.945970 | 1.14 × 10⁻¹³ | 2.74 | [Diagnostic](../data/runs/7c985e5b-e4b2-4e2d-b749-e78bf49485b7/manifest.json) |
| Historical | 30 | 410.927 | −0.446570 | 0.09 | −1.835301 | 7.11 × 10⁻¹⁵ | 18.17 | [Diagnostic](../data/runs/13f3d902-ba14-4cb9-849e-cfab0f654cf0/manifest.json) |
| Historical | 15 | 411.393 | −0.969165 | 0.02 | −3.987559 | 1.07 × 10⁻¹⁴ | 24.33 | [Diagnostic](../data/runs/4f1fc25c-81b4-4b31-a07e-d707f9519491/manifest.json) |
| Historical | 5 | 411.712 | **−1.008600** | 0.01 | −4.153036 | 7.11 × 10⁻¹⁵ | 25.55 | [Validation failed](../data/runs/992fb05a-335b-4a82-949b-ac6694fc8cf9/manifest.json) |

Local diagnostic counts include each component that exceeded its cumulative allowance at any exchange boundary. The largest signed event residual is selected by absolute magnitude. The per-component allowance is the greater of 0.001 m³ and 1% of the sum of initial component storage and cumulative admission. The original whole-network 1% criterion applies separately.

| Event | Step s | 001 residual m³ | 025 residual m³ | Largest event residual, component and m³ | Components exceeding allowance at any interval |
|---|---:|---:|---:|---|---:|
| Synthetic | 30 | +4.617 | +0.819 | 004, +11.343 | 13/31 |
| Synthetic | 15 | +0.999 | +2.306 | 004, +11.426 | 13/31 |
| Synthetic | 5 | +0.501 | +0.501 | 004, +21.039 | 12/31 |
| Historical | 30 | −2.446 | −1.504 | 024, +2.925 | 12/31 |
| Historical | 15 | −2.449 | −1.500 | 001, −2.449 | 12/31 |
| Historical | 5 | −2.450 | −1.494 | 001, −2.450 | 12/31 |

**Production configuration.** Use the verified-only mode, pinned P5 run `cf05d6b6-e191-405e-b8bc-92c04873b9cb`, adaptive DYNWAVE with a **15 s maximum**, inherited 8 trials, 0.001524 m head tolerance, EXTRAN surcharge, ponding disabled, 30 s hydraulic observations and a 300 s exchange interval. The 15 s step passed the aggregate comparison for both storms and reduced provisional nonconvergence in both relative to 30 s. The 5 s step increased historical runtime and crossed 1%. All three steps are indistinguishable for the currently supported zero-transfer use. There is no evidence of an optimal step for a physically connected network. [Configuration](../config/coupling_production.json) · [P4 parent](../data/runs/2277279d-af8a-44d3-8e79-c69d8a378ae3/manifest.json) · [P5 parent](../data/runs/cf05d6b6-e191-405e-b8bc-92c04873b9cb/manifest.json)

| Verified-only event | 30 s run / runtime | 15 s default / runtime | 5 s run / runtime | Whole residual at all steps, m³ | Closing surface storage, m³ |
|---|---|---|---|---:|---:|
| Synthetic, 12 intervals | [1.89 s](../data/runs/5460e661-2cc7-46ec-8353-283176a7b1d0/manifest.json) | [1.76 s](../data/runs/ba3370fa-9f4c-41c7-9c2a-14506bbe06c1/manifest.json) | [1.82 s](../data/runs/29c6a520-20cd-4e50-9f55-69c54d031048/manifest.json) | +5.82 × 10⁻¹¹ | 264,750.642 |
| Historical, 228 intervals | [19.96 s](../data/runs/a122e456-51d1-4808-96b4-4c742f09e033/manifest.json) | [22.84 s](../data/runs/e8723c21-a3f0-46e4-a4e0-f466affec187/manifest.json) | [27.29 s](../data/runs/a69bc12f-63ae-432d-b4e0-d9f2b605a954/manifest.json) | +3.27 × 10⁻¹¹ | 18,315.330 |

All six verified-only runs had zero admission, return, discharge, component residual and reported nonconvergence. The drainage domain retained its 0.049987 m³ opening storage. Native continuity was its near-zero sentinel of 0.000001%. Each P3 depth frame and mask matched cell by cell, including the final repeated frame at settlement. The two 15 s default runs qualified for production. The benchmark modes remain diagnostic even when aggregate continuity passes. Across the six benchmark runs the largest difference between P6 whole-system and native drainage residuals was 1.15 × 10⁻¹⁰ m³. The maximum interval exchange error was 1.14 × 10⁻¹³ m³ in this matrix and 1.71 × 10⁻¹³ m³ in the earlier controlled solves.

## Implementation changes

| File | Change |
|---|---|
| [coupling_production.json](../config/coupling_production.json) | Pins the prepared model, solver, step and verified-only mapping. The existing archived coupling model configuration is still usable by the checksum verifier. |
| [run_coupling.py](../scripts/data/run_coupling.py) | Resolves the production default, rejects inconsistent default mapping or pinned routing step, writes interval component balances, and records hydraulic qualification in both summary and manifest. |
| [component_continuity.py](../scripts/data/component_continuity.py) | Balances every disconnected component each exchange interval using measured lateral volume, integrated flooding, native outfall increment and opening/closing storage. Tracks transient exceedances through the end of the run and checks telescoping against the separate event ledger. |
| [verify_coupling.py](../scripts/data/verify_coupling.py) | Rebuilds interval admission, flooding, storage and residuals from independent node/link sample tables and confirms the exceedance list, external-discharge component and event totals. Older archived runs retain their original checks. |
| [replay_terminal_storage.py](../scripts/data/replay_terminal_storage.py) | Replays checksum-attested forcing and geometry in native SWMM, checks the unmodified control, and stores isolated diagnostic runs for longitudinal refinement. |
| [test_coupling_runs.py](../scripts/data/test_coupling_runs.py) | Adds a live dry-terminal native storage regression, a cancellation/transient-error regression, and checks that numerical subdivision preserves section, profile and total reach length. Explicit benchmark use is tested through the normal runner. |
| [surface-drainage-coupling.md](surface-drainage-coupling.md) and this report | Document the default, verification, experiments and scope of the hydraulic results. |

## Regression and reproduction

The three suites passed **222 tests** with zero skips. The P4/P5/P6 suite passed 78 tests, the existing P7 and upstream suite passed all 89, and the rainfall, spatial-runoff and manifest suites passed 55. Warnings concerned deprecated affine multiplication. The following PowerShell commands run from the repository root.

~~~powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/p6-close-tests-v3 scripts/data/test_coupling_runs.py scripts/data/test_coupling.py scripts/data/test_drainage_network.py scripts/data/test_swmm.py -q --tb=short
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/p6-verified-replay-upstream scripts/data/test_inundation_runs.py scripts/data/test_inundation.py scripts/data/test_working_terrain.py scripts/data/test_surface_routing.py scripts/data/test_historical_p3_rainfall.py scripts/data/test_dem_registration.py scripts/data/test_water_budget.py -q --tb=short
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/p6-verified-replay-inputs scripts/data/test_spatial_runoff.py scripts/data/test_run_manifest.py scripts/data/test_temporal_rainfall.py scripts/data/test_spatial_rainfall.py scripts/data/test_mosdac_rainfall.py scripts/data/test_rainfall_archive.py -q -rs --tb=short
~~~

The matrix audit checked 12 manifests and their archived inputs/outputs, 1,452 surface states and 44,640 component intervals. Eleven runs passed aggregate validation. The historical 5 s provisional benchmark exited with status 1 and retained its failed manifest. A separate audit rechecked all eight earlier controlled runs and their 968 surface states. Historical P3 forcing uses the Bellandur MOSDAC event from 1 September 2022. The synthetic forcing contains 12 five-minute intervals. Run the following commands to regenerate the matrix and the four native replays. Each solve creates a fresh run ID.

~~~powershell
$storms = [ordered]@{ synthetic='d2e57949-2b1f-4ad4-b537-cc8abfdca24a'; historical='8330b12d-4da0-499c-8098-e63920c7764a' }
$models = [ordered]@{ '30'='7bceb050-e2ae-4409-a5fe-8387d9b9e932'; '15'='cf05d6b6-e191-405e-b8bc-92c04873b9cb'; '5'='99ee98a7-f9e6-472b-bd17-715672b2fa5d' }
$matrix = @()
$production = @()
foreach ($eventName in $storms.Keys) {
    foreach ($step in $models.Keys) {
        foreach ($mode in 'verified-only','provisional-benchmark') {
            $arguments = @('--p3-run', $storms[$eventName])
            $defaultRun = $step -eq '15' -and $mode -eq 'verified-only'
            if (-not $defaultRun) { $arguments += @('--p5-run', $models[$step], '--mapping-mode', $mode) }
            $out = & $py scripts/data/run_coupling.py @arguments
            $expected = [int]($eventName -eq 'historical' -and $step -eq '5' -and $mode -eq 'provisional-benchmark')
            if ($LASTEXITCODE -ne $expected) { throw "Unexpected result for $eventName/$step/$mode" }
            $id = ($out | ConvertFrom-Json).run_id
            $matrix += $id
            if ($defaultRun) { $production += $id }
        }
    }
}
& $py scripts/data/verify_coupling.py @matrix
foreach ($n in 1,2,4,8) {
    & $py scripts/data/replay_terminal_storage.py --source-run 88f0ba4c-f774-42f4-953d-4dc9c3906470 --links drn_l_00029 drn_l_00004 --subreaches $n
    if ($LASTEXITCODE) { throw "Terminal replay failed for $n subreaches" }
}
& $py scripts/data/replay_terminal_storage.py --source-run 3ba8aeda-42b2-4867-8974-7ae1656ea97a --links drn_l_00029 drn_l_00004 --subreaches 1
$controlled = @(
    '3ba8aeda-42b2-4867-8974-7ae1656ea97a','5eace3a8-eac2-4731-a3cb-24b4dbc90a5b',
    'f05933fb-f6cf-4525-b097-0e53ea3fea1b','ad772101-3ef2-4824-9a04-97cea72e1d67',
    '88f0ba4c-f774-42f4-953d-4dc9c3906470','eae81c3b-b38a-4d05-a6a9-be5ddaf57655',
    '28fe0f1c-37a9-4d93-9e88-004f186f8dd3','07b591fc-4634-4902-9191-4d2c4a50bf6b'
)
& $py scripts/data/verify_coupling.py @controlled
~~~

P7 independently validated the six archived evaluations across 724 states. Fresh P7 evaluations of both production P6 runs reproduced all 252 raster arrays and masks and the geometries in all 246 vector files across the two archived verified-only cases. The synthetic footprint contained 1,341 ever-wet cells and the historical footprint contained 93. [Fresh synthetic evaluation](../data/runs/5295059b-4f2e-4590-835f-28ddaaf96588/manifest.json) · [Fresh historical evaluation](../data/runs/d267c01b-fad1-424e-8399-087cac390e89/manifest.json)

~~~powershell
$evaluations = foreach ($id in $production) {
    $out = & $py scripts/data/generate_inundation.py --source-run $id
    if ($LASTEXITCODE) { throw "P7 failed for $id" }
    ($out | ConvertFrom-Json).run_id
}
& $py scripts/data/verify_inundation.py @evaluations
& $py scripts/data/verify_inundation.py 0a912cc0-a53e-4cfc-8469-3efca5be5448 09daafdb-d130-47a9-86c7-ee07b287432c bedd0401-8425-4ce2-8739-e8836355ea42 4c1b9a21-d37f-4731-95ad-4e2a9cc8dc48 19f86c6c-c301-46ff-a68b-387d9bdae717 3aa4570b-640d-4685-89ed-31209ae19530
~~~

## Phase 3 status and remaining evidence

| Task | Status | Basis |
|---|---|---|
| 3.1–3.3 | COMPLETE | Registered terrain, catchment partitions and P3 surface routing retain their [documented verification](phase-3-task-3.7.md). |
| 3.4 | COMPLETE | Spatial losses and historical rainfall replay passed upstream regression. [Task 3.4 report](phase-3-task-3.4-final.md) |
| 3.5 | COMPLETE | Mapped topology and assumed-boundary SWMM benchmark passed the P4/P5 suite. [Task 3.5 report](phase-3-task-3.4-3.5.md) |
| 3.6 | **PARTIAL** | The production zero-transfer interface is numerically verified. Hypothetical nonzero hydraulic response still exhibits local storage errors, synthetic nonconvergence and a historical 5 s aggregate failure. |
| 3.7 | COMPLETE | All 89 baseline regression tests passed and the two fresh production evaluations reproduced the archived flood maps. [Task 3.7 report](phase-3-task-3.7.md) |

**Phase 3 remains open on Task 3.6.** Zero physical inlets have been verified. The 14 opt-in junction matches have no observed inlet flows or levels for calibration. Receiving-water connectivity, surveyed inverts and measured conduit dimensions are unavailable for the two implicated reaches. A different physical boundary or storage curve would require that evidence. A numerical remedy within the existing assumed geometry would require a conservative treatment of partial conduit filling that passes component and whole-network checks across both events and under refinement. The tested solver options and reach subdivisions do not meet that standard.
