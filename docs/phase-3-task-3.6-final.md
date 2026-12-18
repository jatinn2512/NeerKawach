# Task 3.6 final hydraulic investigation

**Verdict: PARTIAL.** Surface routing, the P3/P5 exchange interface, clock alignment and volume settlement passed verification. In the provisional historical benchmark, SWMM accumulates excess modeled hydraulic storage in two closed-terminal components. In the synthetic storm, large local errors of opposite sign coexist with acceptable aggregate continuity. The tests support use of the zero-verified-inlet default and of explicitly labeled sensitivity runs. They do not establish stable, physically calibrated drainage response.

## Controlled comparisons

The original two-event comparison varied the routing step across 30, 15 and 5 s. At inherited settings, synthetic continuity was +0.867%, +0.614% and +0.570% respectively. Historical continuity was −0.447%, −0.969% and −1.009%. The verified-only runs at 30 s reproduced every standalone P3 depth frame. [Baseline runs and complete balances](phase-3-task-3.6.md)

For the follow-up, the more difficult setting for each diagnostic was held fixed: 30 s for synthetic nonconvergence and 5 s for historical continuity. The P3 rainfall, network, inlet associations, storage geometry, outfall and boundary options were identical within each event. Each comparison changed the iteration limit, head tolerance, or both. Benchmark exchange responds to hydraulic head, so a solver change can also change actual admission. The table reports measurements from the derived INP and SWMM run. Each result links to its manifest.

| Forcing and step | Dynamic-wave settings | Admitted m³ | Whole-system residual m³ | SWMM continuity % | Nonconverging steps % | 1% criterion |
|---|---|---:|---:|---:|---:|---|
| Synthetic 30 s | Inherited | 3,043.109 | +26.370 | +0.86654 | 23.50 | [Pass](../data/runs/3ba8aeda-42b2-4867-8974-7ae1656ea97a/manifest.json) |
| Synthetic 30 s | 50 trials only | 3,041.335 | +14.988 | +0.49280 | 6.28 | [Pass](../data/runs/5eace3a8-eac2-4731-a3cb-24b4dbc90a5b/manifest.json) |
| Synthetic 30 s | 0.0001 m head tolerance only | 2,969.264 | +31.356 | +1.05600 | 35.32 | [Fail](../data/runs/f05933fb-f6cf-4525-b097-0e53ea3fea1b/manifest.json) |
| Synthetic 30 s | Both | 2,969.374 | +19.390 | +0.65299 | 5.88 | [Pass](../data/runs/ad772101-3ef2-4824-9a04-97cea72e1d67/manifest.json) |
| Historical 5 s | Inherited | 411.712 | −4.153 | −1.00860 | 0.01 | [Fail](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/manifest.json) |
| Historical 5 s | 50 trials only | 411.712 | −4.776 | −1.15994 | 0.00 | [Fail](../data/runs/eae81c3b-b38a-4d05-a6a9-be5ddaf57655/manifest.json) |
| Historical 5 s | 0.0001 m head tolerance only | 411.712 | −4.153 | −1.00846 | 0.01 | [Fail](../data/runs/28fe0f1c-37a9-4d93-9e88-004f186f8dd3/manifest.json) |
| Historical 5 s | Both | 411.712 | −4.776 | −1.15980 | 0.00 | [Fail](../data/runs/07b591fc-4634-4902-9191-4d2c4a50bf6b/manifest.json) |

## Where the discrepancies arise

The new component ledger integrates lateral inflow and flooding per node, records initial and final node-plus-link storage per connected component, and assigns native external discharge to the component containing the model's single outfall. Its reconciliation check compares the sum of these independently assembled budgets with SWMM's native routing budget. Both use m³. The SWMM continuity percentage uses the drainage denominator. P6 independently balances gross rainfall, surface losses, surface and drainage storage, external outflow and unmapped flooding across the entire system. Paired internal transfers cancel.

- **Historical 5 s.** Native external inflow was 411.712 m³, flooding was 271.804 m³, outfall discharge was 2.250 m³ and net storage increased 141.811 m³. Components 001 and 025 admitted 18.562 and 27.846 m³ respectively. Their final storages were 21.015 and 29.341 m³, with just 0.002 and 0.001 m³ initially and zero flooding or discharge. Their combined storage discrepancy was −3.944 m³. Component 024 contributed all 271.804 m³ of flooding and a +0.595 m³ residual. More iterations removed reportable nonconvergence while the global residual grew. These data localize the discrepancy to native hydraulic routing and storage. They cannot identify a particular unmeasured pipe property as its cause. [Historical component ledger](../data/runs/88f0ba4c-f774-42f4-953d-4dc9c3906470/coupling/results/coupling_water_balance.json)
- **Synthetic 30 s.** The assumed free outfall, node 00033, appears in SWMM's nonconvergence list on 23.50% of steps. Link 00017 was the timestep-critical element on 57.50%. The outfall component contributed −8.929 m³, and closed-terminal components 004 and 009 contributed +11.343 and +8.305 m³. These opposing discrepancies explain why the global percentage alone understates the local numerical uncertainty. Increasing the iteration limit helped this case, but provided no common remedy across both events. [Native routing report](../data/runs/3ba8aeda-42b2-4867-8974-7ae1656ea97a/coupling/results/bellandur_coupled.rpt)
- **Exchange.** The largest interval capture or return discrepancy in all eight follow-up runs was 1.7053 × 10⁻¹³ m³, matching the previous benchmark precision. The P6/P3 clock and half-step funding scheme remained unchanged. All eight runs passed the separate artifact, depth and admission audit, including runs that correctly exited nonzero for failed hydraulic continuity.

The 30 closed-terminal components, the single assumed free boundary and assumed hydraulic dimensions come from the P5 benchmark. P6's 14 enabled junction associations are hypotheses. The fifteenth candidate targets the outfall and stays inactive. The default continues to admit no water with the available evidence. Identifying real inlet capacities, downstream boundary levels or urban underground storage requires measurements.

## Implementation and tests

`run_coupling.py` now records component budgets and supports independent convergence controls. `config/coupling_model.json` exposes the two single-factor profiles. `test_coupling_runs.py` checks option isolation, outfall allocation and reconciliation of component residuals with native volumes. The P4/P5/P6 suite passed **75 tests**, with two affine-transform pending-deprecation warnings. The earlier 14 baseline manifests and published outputs are preserved.

```powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
$cases = @(
  @('d2e57949-2b1f-4ad4-b537-cc8abfdca24a','7bceb050-e2ae-4409-a5fe-8387d9b9e932'),
  @('8330b12d-4da0-499c-8098-e63920c7764a','99ee98a7-f9e6-472b-bd17-715672b2fa5d')
)
$ids = @()
foreach ($case in $cases) {
    foreach ($profile in 'p5','iterations','head','tighter') {
        $s = & $py scripts/data/run_coupling.py --p3-run $case[0] --p5-run $case[1] --mapping-mode provisional-benchmark --solver-profile $profile
        $ids += ($s | ConvertFrom-Json).run_id
    }
}
& $py scripts/data/verify_coupling.py @ids
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/task37-hydraulic-tests scripts/data/test_coupling_runs.py scripts/data/test_coupling.py scripts/data/test_drainage_network.py scripts/data/test_swmm.py -q --tb=short
```
