# P6 surface–drainage coupling

P6 advances the Bellandur P3 surface model and the EPA SWMM model from a specified P5 run. The P5 manifest identifies the validated P4 network. Every execution writes a new `data/runs/<P6 UUID>/coupling/` directory. The run with the original uniform storm and unconditional candidate transfers remains archived under `data/coupling/`. [Original numerical benchmark](../NEERKAWACH_PHASE_1_FINAL_CLOSURE.md)

## Run a scenario

From the repository root, select a successful P3 run with the rainfall-excess product. The default command uses the P5 snapshot and 15 s maximum routing step pinned in `config/coupling_production.json`. Restore the pinned P5 and its P4 parent from the run archive when moving the workflow. An explicit `--p5-run` selects another prepared model for comparison. Older P3 snapshots can be replayed with their original inputs to produce the required bands in a new run directory.

```powershell
python scripts/data/run_coupling.py --p3-run $p3
python scripts/data/run_coupling.py --p3-run $p3 --p5-run $p5 --mapping-mode provisional-benchmark
python scripts/data/verify_coupling.py $p6
```

The default `verified-only` mode admits zero water with the current network. P4 has 15 isolated terrain candidates and zero verified inlet connections. The benchmark projects their source coordinates onto P3's 30 m grid, checks the original cell identifier, both P4 geometry endpoints, distance, provenance, receiving node and P5 mapping. Fourteen resolve to modeled junctions. One targets the assumed outfall and stays inactive. Distance confidence describes the nearest-node match. Each candidate retains its original evidence, eligibility and status in `metadata/coupling_connections.json`. New or unknown mapping schemas require explicit review.

## Surface and model clocks

P3 publishes `results/rainfall_excess_m.tif` and identifies the DEM in `summary.json`. Each float64 band holds **metres per interval after coefficient and infiltration losses and before surface routing**. Band descriptions identify the corresponding P3 ledger row. P6 checks the upstream run IDs, input and output hashes, grid, masks, units, ordering, and the per-band volume against rainfall minus losses. It reuses P3's D8 route step. SWMM rainfall is zero throughout the derived input. The standalone P3 depth sequence serves as a reference for the verified-only run.

At each 300 s interval P6 first applies any overflow from the preceding interval, routes the interval excess and reserves water. SWMM integrates the resulting generated lateral inflow over the same interval. Surface frames use the opening exchange timestamp for this operator split. The last frame settles remaining reservations and overflow. Historical ledgers retain the satellite observation labels and the relative interval bounds. The SWMM epoch of 2000-01-01 is arbitrary. Absolute historical interval bounds remain unknown.

## Capacity and settlement

The benchmark reserves the smallest of the routed surface water at the cell, 0.25 m³/s times 300 s, and the remaining capacity budget of the receiving node. Each conduit endpoint supplies half the currently unoccupied modeled circular conduit volume. Outstanding reservations reduce the node budget, and all candidates targeting the same node consume it once in connection-ID order. If modeled node head reaches its DEM ground elevation, no new reservation is made there. This is an interval-opening capacity estimate based on P5's assumed geometry and hydraulic state. It describes a numerical sensitivity, with no surveyed inlet rating or receiving-water connection.

P6 funds the transition between successive SWMM rates, then debits actual admissions from the engine's per-node cumulative lateral volume. Candidates sharing a receiver pay in proportion to their reservations. The final refund goes to the original cell. P6 integrates flooding across every native hydraulic step and compares the total with the native solver. Active cells at a flooding receiver share its return equally. Flooding at all other nodes is counted as external loss. Engine observations are sampled every 30 s. The specified P5 routing step must divide that interval. Link velocity comes from the SWMM binary at those same timestamps.

## Results and acceptance

- `results/coupling_summary.json` identifies the upstream runs, mode, clock, solver diagnostics and outputs.
- `results/coupling_water_balance.json` gives every surface and exchange budget, native flow continuity, external losses, drainage storage, reservations, refunds and the whole-system residual. The net exchange cancels from the combined budget.
- `results/*timeseries.csv` contains requested reservations, bounds, actual admissions, overflow, node states and link states. Depth frames and a maximum-depth GeoTIFF preserve the DEM mask.
- `results/component_interval_balance.csv` records opening and closing node-plus-link storage, measured admission, flooding, external discharge, and signed interval and cumulative residuals for every connected component every 300 s. Only the component containing the modeled free outfall receives its discharge. The verifier reconstructs the component balances from the separate hydraulic sample files.
- `results/p6_validation.json` and the parent run manifest record numerical failures. Surface and exchange tolerance is 0.001 m³. Native continuity and whole-system closure must meet the existing 1% hydraulic allowance. The strict 0.001 m³ whole-system comparison is a separate diagnostic. The CLI exits nonzero on failed acceptance.
- `--solver-profile p5` inherits P5's dynamic-wave convergence options. The `iterations` profile sets the maximum number of trials to 50. The `head` profile sets the head tolerance to 0.0001 m. The `tighter` profile applies both changes. Component budgets identify which closed boundaries or outfall components contribute to the native residual. [Controlled comparison and component balances](phase-3-task-3.6-final.md)

Benchmark P5 geometry includes assumed diameters and inverts, 30 closed-terminal components and one assumed free outfall. A simulated hydraulic return is specific to those assumptions. Rainfall observations supply forcing only. [Measured synthetic and historical results](phase-3-task-3.6.md)

Read `hydraulic_qualification.use` in the run summary or manifest before interpreting a result. The pinned 15 s verified-only configuration qualifies for `production` when it has zero active inlets, zero capture and return, zero measured nonconverging hydraulic steps, and passes the surface, exchange, whole-system and component checks. Each component must pass both the individual interval and event-to-date checks. Each uses the larger of 0.001 m³ and 1% of the sum of the corresponding opening storage and admission. The native step counts and elapsed end times of nonconverging steps appear in `numerical_diagnostics`. Failed qualification of the selected configuration gives `rejected`. Explicit alternative configurations, including all hypothetical transfers, give `diagnostic_only`. An aggregate hydraulic failure exits nonzero and retains the run. [Operating envelope, benchmark failures and current verdict](phase-3-task-3.6-operating-envelope.md)
