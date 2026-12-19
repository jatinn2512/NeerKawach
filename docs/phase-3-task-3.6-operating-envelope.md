# Task 3.6 acceptance for the verified-only configuration

**Verdict — COMPLETE for the supported zero-transfer configuration.** On both the historical and synthetic storms, the default 15 s run reproduced every P3 surface-depth frame, conserved water in all 31 drainage components at every exchange boundary, and had zero nonconverging hydraulic steps. The 14 hypothetical inlet associations remain an opt-in diagnostic. Their historical 5 s run still fails the native 1% criterion. Their 15 s runs pass aggregate continuity in both storms and exceed local hydraulic allowances in both.

The completion decision uses the current acceptance criteria, which allow explicit exclusion of unsupported diagnostic configurations. The previous PARTIAL verdict included stability of hypothetical transfers in its completion criteria. The hydraulic results of that investigation remain reproducible. [Prior closure investigation](phase-3-task-3.6-closure.md)

## Reproduction and dry-end test

Before changing any code, the historical 5 s run returned exit status 1, native continuity **−1.008599932%** and a whole-system residual of **−4.153035967 m³**. The run used EPA SWMM 5.2.4 (build 52004), swmm-toolkit 0.17.0 and PySWMM 2.1.0. The installed Windows `swmm5.dll` SHA-256 was `8e898b7ecd63145b450c3264522ce095d28cc0ae175805fa104dddcf486cee06`. [Reproduction manifest](../data/runs/39dbc39f-718a-48aa-8702-3a073f8f3759/manifest.json)

| Historical 5 s component | Opening storage m³ | Admission m³ | Flooding / discharge m³ | Closing storage m³ | Residual before / after m³ | Peak cumulative error magnitude m³ |
|---|---:|---:|---:|---:|---:|---:|
| 001 | 0.002161 | 18.562073 | 0 / 0 | 21.014715 | −2.450482 / −2.450482 | 2.450482 |
| 025 | 0.000903 | 27.845544 | 0 / 0 | 29.340945 | −1.494498 / −1.494498 | 2.034401 |

In each component the downstream junction filled while the upstream end of its conduit stayed dry. Each companion conduit retained its opening storage. The two residuals sum to −3.944980 m³. The full drainage budget has 411.712480 m³ of native inflow, 271.804253 m³ of flooding, 2.249978 m³ of discharge and a 141.811285 m³ increase in storage. The independently assembled P6 whole-system residual includes rainfall, losses, surface boundary outflow, unmapped flooding and storage in both domains. The internal exchanges cancel. Native and whole-system residuals agree to 4.1 × 10⁻¹¹ m³ in this case. [Native report](../data/runs/a1398361-7a22-449e-af27-9e0f215d71bf/coupling/results/bellandur_coupled.rpt) · [Whole-system ledger](../data/runs/a1398361-7a22-449e-af27-9e0f215d71bf/coupling/results/coupling_water_balance.json)

Across 228 five-minute intervals, the first local errors above 10⁻⁶ m³ occurred at elapsed 09:05 in 001 and 08:35 in 025. The largest single-interval errors were −0.352030 m³ at 14:25–14:30 in 001 and −0.296221 m³ at 10:30–10:35 in 025. A native replay using the recorded rates reproduced the interval admissions and both component totals. The complete series retains both signs and the partial recovery in 025. [Independent native replay, 456 interval balances](../data/runs/fb407545-2080-471c-aab7-70a71854dce2/replay/intervals.csv)

For a circular reach with one wet end, SWMM's dry-end branch sets the through-flow to zero. Neglecting its small dry-depth floor, SWMM reports storage `L A(y)/2`, where `A` is the wet cross-sectional area, `L` is conduit length, and `y` is lower-end depth. The effective surface area used to advance head is `L [W(y/2) + W(y)]/4`, where `W` is the water-surface width. It differs from the derivative of the reported storage, `L W(y)/2`. This numerical inconsistency on the assumed model geometry explains why independently measured P6 admissions coexist with excess native stored volume. [EPA conduit storage](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dwflow.c#L142-L166) · [EPA dry-end surface area](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dwflow.c#L459-L475) · [EPA head update](https://github.com/USEPA/Stormwater-Management-Model/blob/v5.2.4/src/solver/dynwave.c#L643-L655)

The new isolated test investigated a change to the head update. At each exchange boundary it solved the native endpoint storage equation for depth using actual cumulative admission and opening conduit storage. It also integrated circular segment area along the existing straight invert under a level free surface. This second calculation uses only the prepared model's geometry. Its volume below the crown is `π L D³ / (8 Δz)` when the invert drop `Δz` is at least one diameter `D`. Independent numerical integration across horizontal strips verified the expression.

| Component | Native closing depth m | Trial depth from endpoint storage m | Native closing conduit storage m³ | Sloping pool at native depth m³ | Sloping pool at lower-end crown m³ |
|---|---:|---:|---:|---:|---:|
| 001 | 0.457999 | 0.416759 | 21.012945 | 2.704740 | 15.684127 |
| 025 | 0.864925 | 0.814749 | 29.340307 | 5.894266 | 7.979372 |

The trial inverted its own equation to within 1.25 × 10⁻¹⁴ m³. That measures algebraic consistency only. Both admissions exceed the volume that a level pool on the modeled slope can hold below the lower crown. The endpoint trial still predicts a depth below the crown. Choosing which head to return to P6 changes future inlet capacity, surcharge and flooding. A change to this single dry-end branch therefore lacks independent validation for those transitions. Synthetic errors also occur in other components. The release retains the stock engine, original conduit geometry and measured residuals. [Reproducible geometry diagnostic](../scripts/data/check_terminal_geometry.py)

## Solver comparison

The default inherits P5's adaptive DYNWAVE, EXTRAN surcharge, 8 trials and 0.001524 m head tolerance. At synthetic 30 s, increasing trials to 50 reduced reported nonconvergence from 23.50% to 6.28%. Tightening the head tolerance alone to 0.0001 m raised it to 35.32% and raised continuity error to +1.05600%. At historical 5 s, 50 trials eliminated reported nonconvergence and worsened continuity to −1.15994%. Head tolerance alone produced −1.00846% and both controls produced −1.15980%. [Eight controlled comparisons and native report links](phase-3-task-3.6-final.md)

A second experiment changed only the native surcharge option under the recorded rates. Every trial used the original conduit count. The EXTRAN controls reproduced the coupled runs. SLOT reduced reported nonconvergence but pushed all three whole-network errors outside 1%.

| Fixed forcing | EXTRAN continuity / nonconvergence % | SLOT continuity / nonconvergence % | SLOT terminal residuals 001 / 025, m³ | Native runs |
|---|---:|---:|---:|---|
| Synthetic 15 s | +0.61408 / 13.25 | +5.10238 / 1.56 | +20.538905 / +3.859969 | [Control](../data/runs/a57ae27e-d72f-49d0-9df2-6a39cb6f5dcb/manifest.json) · [SLOT](../data/runs/c438140c-eeb0-48dd-8fb1-a2bddfd6d652/manifest.json) |
| Historical 15 s | −0.96917 / 0.02 | +10.35436 / 0.00 | −2.448585 / −1.499489 | [Control](../data/runs/b7944250-4885-46b3-9413-164e8d432d61/manifest.json) · [SLOT](../data/runs/f4bf6353-dabc-45c1-af40-1e316864235e/manifest.json) |
| Historical 5 s | −1.00860 / 0.01 | +10.58305 / 0.00 | −2.450482 / −1.494514 | [Control](../data/runs/fb407545-2080-471c-aab7-70a71854dce2/manifest.json) · [SLOT](../data/runs/f85a723b-e28e-461e-83ce-7aabc93e9b16/manifest.json) |

## Coupled results at all three routing steps

The maximum routing step varies by row. Failed steps are the union of all nodes failing on each native step. The percentage uses the observed native step count. Exchange error is the largest absolute capture or return error in a five-minute interval. Runtime is one wall-clock measurement from manifest creation to completion, including outputs and checksums.

| Event | Mode | Step s | Native continuity % | Failed / total steps (%) | Whole residual m³ | Max exchange error m³ | Runtime s | Manifest |
|---|---|---:|---:|---:|---:|---:|---:|---|
| Synthetic | Verified | 30 | +0.000001 | 0/121 (0.0000%) | +5.82077e-11 | 0 | 1.72 | [Diagnostic](../data/runs/abcfc06f-8f70-4f71-a665-0068667d78a7/manifest.json) |
| Synthetic | Verified | 15 | +0.000001 | 0/241 (0.0000%) | +5.82077e-11 | 0 | 1.27 | [Production](../data/runs/3a914ea1-29c2-40d8-875c-51b7b53643ca/manifest.json) |
| Synthetic | Verified | 5 | +0.000001 | 0/721 (0.0000%) | +5.82077e-11 | 0 | 1.36 | [Diagnostic](../data/runs/846f24be-4025-4d90-b1a1-d5a2d39dbd27/manifest.json) |
| Synthetic | Hypothetical | 30 | +0.866539 | 47/200 (23.5000%) | +26.3702 | 5.68e-14 | 1.15 | [Diagnostic](../data/runs/e1d16b90-45d1-4725-b008-6b3f8d326f58/manifest.json) |
| Synthetic | Hypothetical | 15 | +0.614080 | 33/249 (13.2530%) | +18.9317 | 5.68e-14 | 1.20 | [Diagnostic](../data/runs/f9c07a16-48b0-4cb0-9be8-6dda5af013fa/manifest.json) |
| Synthetic | Hypothetical | 5 | +0.570053 | 73/721 (10.1248%) | +17.946 | 1.14e-13 | 1.31 | [Diagnostic](../data/runs/5baa2a90-e759-444d-85be-091fa91026ef/manifest.json) |
| Historical | Verified | 30 | +0.000001 | 0/2281 (0.0000%) | +3.27418e-11 | 0 | 10.95 | [Diagnostic](../data/runs/a8b56813-e045-40ac-a56e-0602732ff397/manifest.json) |
| Historical | Verified | 15 | +0.000001 | 0/4561 (0.0000%) | +3.27418e-11 | 0 | 11.17 | [Production](../data/runs/5d59d1cc-b5d9-4960-934e-5be14886ce3e/manifest.json) |
| Historical | Verified | 5 | +0.000001 | 0/13681 (0.0000%) | +3.27418e-11 | 0 | 12.67 | [Diagnostic](../data/runs/b8b2411d-8e05-4043-b4a2-305d627328c3/manifest.json) |
| Historical | Hypothetical | 30 | -0.446570 | 2/2283 (0.0876%) | -1.8353 | 7.11e-15 | 11.19 | [Diagnostic](../data/runs/0493c3e6-f08e-4727-8d63-284e2f8e165d/manifest.json) |
| Historical | Hypothetical | 15 | -0.969165 | 1/4561 (0.0219%) | -3.98756 | 1.07e-14 | 11.21 | [Diagnostic](../data/runs/9c6d359c-b6d4-4fb7-977e-9640370ddc21/manifest.json) |
| Historical | Hypothetical | 5 | -1.008600 | 2/13681 (0.0146%) | -4.15304 | 7.11e-15 | 12.73 | [Failed](../data/runs/a1398361-7a22-449e-af27-9e0f215d71bf/manifest.json) |

The next table gives closing minus opening storage and maximum absolute component residual at three scales. The last column counts distinct components exceeding either local allowance at any time. Both allowances apply the existing 1% to the corresponding opening storage plus admission with the existing 0.001 m³ absolute floor. All 31 components were evaluated in every run.

| Event | Mode | Step s | Surface Δstorage m³ | Drainage Δstorage m³ | Max interval m³ | Max cumulative m³ | Max event-end m³ | Components over limit |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Synthetic | Verified | 30 | 264,750.642 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Synthetic | Verified | 15 | 264,750.642 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Synthetic | Verified | 5 | 264,750.642 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Synthetic | Hypothetical | 30 | 261,765.951 | 2,119.786 | 26.336 | 19.647 | 11.343 | 13 |
| Synthetic | Hypothetical | 15 | 261,707.064 | 2,128.343 | 25.813 | 20.778 | 11.426 | 13 |
| Synthetic | Hypothetical | 5 | 261,649.841 | 2,147.949 | 26.033 | 21.899 | 21.039 | 12 |
| Historical | Verified | 30 | 18,315.330 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Historical | Verified | 15 | 18,315.330 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Historical | Verified | 5 | 18,315.330 | 0.000 | 0.000 | 0.000 | 0.000 | 0 |
| Historical | Hypothetical | 30 | 17,904.403 | 141.663 | 6.449 | 7.404 | 2.925 | 12 |
| Historical | Hypothetical | 15 | 17,903.937 | 141.752 | 6.785 | 4.713 | 2.449 | 12 |
| Historical | Hypothetical | 5 | 17,903.617 | 141.811 | 6.388 | 4.187 | 2.450 | 12 |

## Supported use and engineering changes

The production command takes a P3 run and defaults to pinned P5 run `cf05d6b6-e191-405e-b8bc-92c04873b9cb`, verified-only mapping, 15 s maximum native step, 30 s sampling and 300 s exchange. All three steps reproduce P3 in zero-transfer mode. Compared with 30 s, 15 s lowers the fraction of nonconverging steps in both hypothetical benchmarks. It retains an aggregate pass for both storms, while historical 5 s fails. These measurements justify keeping 15 s as a common reference. They do not establish a physically optimal time step. [Pinned configuration](../config/coupling_production.json)

Production qualification now requires exactly zero active inlets, zero capture and return, and zero measured nonconverging steps. It checks each component's individual five-minute residual as well as its cumulative residual. A large earlier admission can otherwise give a later interval enough cumulative allowance to pass despite an isolated defect. The diagnostic summary and manifest publish both lists of affected components. The native 1% threshold and published event balances are preserved. All six hypothetical comparisons reproduced the previous component event budgets exactly. The historical 5 s benchmark still returns a failed validation.

- [run_coupling.py](../scripts/data/run_coupling.py) counts steps where one or more native node nonconvergence counters advance. It saves their elapsed end times, reconciles the percentage against the printed report and enforces the measured production envelope.
- [component_continuity.py](../scripts/data/component_continuity.py) records interval allowances beside signed component residuals.
- [verify_coupling.py](../scripts/data/verify_coupling.py) reconstructs both component exceedance lists from the node/link samples. It independently rebuilds whole-system closure from upstream rainfall and losses, the surface ledger, external flood CSV, native outfall/losses and component storage. It checks final surface storage against the saved raster using its float32 rounding bound. Earlier archived outputs retain their original format.
- [check_terminal_geometry.py](../scripts/data/check_terminal_geometry.py) compares the isolated head-update trial and sloping-pool volumes against archived conduit, node and component data. [replay_terminal_storage.py](../scripts/data/replay_terminal_storage.py) can select SWMM's surcharge method in an isolated diagnostic.
- [test_coupling_runs.py](../scripts/data/test_coupling_runs.py) covers later interval errors masked by cumulative throughput, multiple nodes failing on one routing step, and four independent geometry cases from invert to crown. The [coupling guide](surface-drainage-coupling.md) and [previous report](phase-3-task-3.6-closure.md) point to the current verdict.

## Verification and reproduction

**227 regression tests passed, zero skipped** in 56.49 s. This includes the complete 222-test baseline and five new cases. The 158 warnings were affine multiplication deprecations. The independent audit checked 44,640 component intervals and 1,452 surface states across all 12 runs, including the rejected benchmark. The maximum interval exchange discrepancy was 1.14 × 10⁻¹³ m³. Both default runs had zero interval exchange error. Their 0.000001% native continuity is SWMM's near-zero sentinel.

Fresh P7 evaluations matched the archived verified-only results in all 252 raster arrays, masks and grids and all geometries in 246 vector files. The footprint contained 1,341 ever-wet cells for the synthetic storm and 93 for the historical storm. [Synthetic P7 run](../data/runs/7564e65c-1021-4e66-ad69-37d08d8c64a5/manifest.json) · [Historical P7 run](../data/runs/f1cb2fb6-c6f6-45fb-a7a6-ea4b18418732/manifest.json)

From the repository root in PowerShell, these commands run the regression suite and the geometry experiment on the independently reproduced failure.

~~~powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/p6-envelope-final-tests scripts/data/test_coupling_runs.py scripts/data/test_coupling.py scripts/data/test_drainage_network.py scripts/data/test_swmm.py scripts/data/test_inundation_runs.py scripts/data/test_inundation.py scripts/data/test_working_terrain.py scripts/data/test_surface_routing.py scripts/data/test_historical_p3_rainfall.py scripts/data/test_dem_registration.py scripts/data/test_water_budget.py scripts/data/test_spatial_runoff.py scripts/data/test_run_manifest.py scripts/data/test_temporal_rainfall.py scripts/data/test_spatial_rainfall.py scripts/data/test_mosdac_rainfall.py scripts/data/test_rainfall_archive.py -q -rs --tb=short
& $py scripts/data/check_terminal_geometry.py --source-run 39dbc39f-718a-48aa-8702-3a073f8f3759 --links drn_l_00029 drn_l_00004
~~~

The following matrix uses the bare production command for each 15 s verified-only run. The explicit model and mapping arguments select the six hypothetical runs and the four verified-only step comparisons.

~~~powershell
$storms = @{ synthetic='d2e57949-2b1f-4ad4-b537-cc8abfdca24a'; historical='8330b12d-4da0-499c-8098-e63920c7764a' }
$models = @{ '30'='7bceb050-e2ae-4409-a5fe-8387d9b9e932'; '15'='cf05d6b6-e191-405e-b8bc-92c04873b9cb'; '5'='99ee98a7-f9e6-472b-bd17-715672b2fa5d' }
$matrix = @()
$production = @()
foreach ($eventName in 'synthetic','historical') {
    foreach ($step in '30','15','5') {
        foreach ($mode in 'verified-only','provisional-benchmark') {
            $arguments = @('--p3-run',$storms[$eventName])
            $defaultRun = $step -eq '15' -and $mode -eq 'verified-only'
            if (-not $defaultRun) { $arguments += @('--p5-run',$models[$step],'--mapping-mode',$mode) }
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
$p7 = foreach ($id in $production) {
    $out = & $py scripts/data/generate_inundation.py --source-run $id
    if ($LASTEXITCODE) { throw "P7 failed for $id" }
    ($out | ConvertFrom-Json).run_id
}
& $py scripts/data/verify_inundation.py @p7
foreach ($id in 'f9c07a16-48b0-4cb0-9be8-6dda5af013fa','9c6d359c-b6d4-4fb7-977e-9640370ddc21','a1398361-7a22-449e-af27-9e0f215d71bf') {
    & $py scripts/data/replay_terminal_storage.py --source-run $id --links drn_l_00029 drn_l_00004
    if ($LASTEXITCODE) { throw "Native control failed for $id" }
    & $py scripts/data/replay_terminal_storage.py --source-run $id --links drn_l_00029 drn_l_00004 --surcharge-method SLOT
    if ($LASTEXITCODE) { throw "Native SLOT run failed for $id" }
}
~~~

## Limits and Phase 3 status

Zero physical inlets have been verified. Fourteen hypothetical associations reach 13 distinct junctions. The fifteenth candidate points to the assumed free outfall and stays excluded. Surveyed inverts, measured conduit dimensions, verified receiving-water connections and inlet-flow or water-level observations remain unavailable where indicated in the source model. A future claim of nonzero production transfer requires fresh hydraulic qualification and evidence for the proposed physical connections. All currently tested hypothetical configurations are unsupported for that claim.

**Task 3.6 is complete within the defined operating envelope.** Tasks 3.1–3.5 and 3.7 retain their documented completion status. This closes the seven Phase 3 engineering tasks on the agreed scope. Field validation of nonzero drainage response and the failed 5 s diagnostic remain open scientific issues. [Upstream and P7 task status](phase-3-task-3.7.md)
