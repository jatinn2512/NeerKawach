# Phase 3 verification of spatial runoff and drainage hydraulics

The final Windows-account verification passed. [Task 3.4 completion report](phase-3-task-3.4-final.md)

Work took place on `feature/phase-3-model-improvements` at `8a9ffc4`. The changes are uncommitted. New inputs and run outputs have separate directories from the published datasets.

| Task | Verdict | Basis |
|---|---|---|
| 3.4 spatial runoff | **PARTIAL** | Both real-input P3 runs and the independent raster and volume audit passed under the Windows account that owns the archive. One historical regression remains access-blocked under the user's account. |
| 3.5A drainage network | **COMPLETE** for the mapped network | A validated, checksummed P4 snapshot preserves the mapped geometry, topology and unknown hydraulic attributes. |
| 3.5B SWMM | **COMPLETE** for the synthetic hydraulic benchmark | Three EPA SWMM runs used the validated snapshot. Numerical convergence, boundary assumptions and missing survey data limit physical interpretation. |

**Overall Task 3.5 verdict: COMPLETE** within the requested engineering scope. Phase 3 remains open. Tasks 3.6 and 3.7 require their own implementation and verification.

## Task 3.4 evidence

The original 60,502-byte rainfall manifest has SHA-256 `068d3d77a49c5602eb9e163e3e45e2a6e60cfeeaf7fac842b5cf1194af7469e9`. Its directory has a protected Windows access-control list granting access to the owner, SYSTEM and Administrators. The owner is `Thinkbook16\CodexSandboxOffline`. The enclosing temporal directory grants access to `Thinkbook16\jxtro`. Running a direct checksum as each account reproduced the distinction. The owner could read the file. The user's access failed even at the fixture's initial `Path.is_file()` call.

The temporal publisher created products inside a Python 3.13 private temporary directory and renamed them into the archive. The move preserved the restrictive permissions. New publications stage under an ordinary, uniquely named child of the destination and inherit its access rules. A regression publication had inheritance enabled on both the published directory and manifest. The original archive and its ACL were preserved.

The synthetic integration test now reads its own real DEM, P2 inputs, configuration and synthetic storm. The historical test still copies the immutable temporal archive and uses the original September 2022 inputs. Under the owner account all 20 focused tests passed. Under the user's account 19 passed. Pytest reported one failure while requesting the historical fixture, before the simulation or its assertions could run.

Fresh acquisition checked the provider's seven SoilGrids VRTs and selected the intersecting source tiles for each layer. Across 8,914 valid 30 m cells, **4,842 had supported sand predictions, 4,072 were provider NoData, and zero lay outside the acquired tiles**. Missing soil covers 2.272 km² of mapped pervious area. The remaining 301 grid cells are DEM NoData. Regression cases separately exercised incomplete tile coverage and rejected inconsistent provenance. The independent native-footprint audit found a maximum land-cover fraction error of 6.58 × 10⁻¹². [Parameter manifest](../data/landcover/processed/dcb7cd05-0f1f-44a6-ac8b-0bd5b123adf4/manifest.json)

| P3 input, mean texture and zero infiltration credit on unknown soil | Steps | Rain m³ | Infiltration m³ | Final storage m³ | Peak depth m | Maximum independent balance residual m³ |
|---|---:|---:|---:|---:|---:|---:|
| Synthetic storm | 12 | 320,904.000 | 56,153.358 | 264,750.642 | 1.67824 | 6.99 × 10⁻¹⁰ |
| Bellandur 2022-09-01 | 228 | 34,897.797 | 16,582.467 | 18,315.330 | 0.57298 | 2.26 × 10⁻¹⁰ |

The verifier reconstructed rainfall and infiltration for every interval, checked the depth masks and maxima, and checked source and output hashes. These volumes use the buffered P3 domain. The SWMM benchmark below uses the smaller canonical bounding box. [Synthetic P3 manifest](../data/runs/291c990a-d156-428f-9fcb-95f0c3d704c5/manifest.json) · [Historical P3 manifest](../data/runs/99242846-584b-4e65-bbf7-d75196f585d5/manifest.json)

## Task 3.5A network

The snapshot contains 91 nodes and 45 mapped links, including 34 government drain links and 11 OSM links. Checks covered case-insensitive identifiers, geographic bounds and CRS, projected node coordinates, endpoint orientation and distance, independently recomputed metric lengths, elevation relationships and connectivity. Legacy one-element projected coordinate arrays are normalized in the new snapshot. The raw KML and OSM hashes matched the published source metadata. [P4 snapshot manifest](../data/runs/2277279d-af8a-44d3-8e79-c69d8a378ae3/manifest.json)

There are 46 weakly connected components, including 31 with links, 24 consisting of a single link, and 15 isolated terrain candidates. Sixty-six nodes have degree one. The DEM falls along 20 digitized links, is level along eight and rises along 17. All 91 surveyed node inverts and all 45 measured conduit slopes, diameters, widths, capacities and roughness values remain unknown. P4 retains the source line order and the location of each mapped feature. A valid endpoint match establishes consistency of the map representation. Survey direction and crossing connectivity remain uncertain. [Network audit](../data/runs/2277279d-af8a-44d3-8e79-c69d8a378ae3/validation/p4_validation.json)

Task 3.3 recorded 1,289 provisional terrain terminals, 15 nearest-node associations and one outfall candidate, with zero confirmed physical outlets. The candidate `drn_n_00033` was chosen by distance to the study-area centre. Its working-grid cell has 900 m² of upstream area and drains onward in the terrain graph. P5 retains this endpoint only as the explicitly configured FREE boundary for reproducing the existing synthetic benchmark. Receiving-water identity, connection and stage are unknown. [Task 3.3 catchment assessment](../data/runs/1c565e15-ba35-42ed-9f5d-3de4f8017133/assessment/catchments.json)

## Task 3.5B hydraulic results

EPA SWMM 5.2.4 ran through PySWMM 2.1.0. Each run verified the P4 snapshot hashes, prepared its own INP, and recorded source, model and output hashes. The builder checks SI units, routing settings, storm cadence, hydraulic ranges, node and section identifiers and subcatchment outlets. Unexpected source hydraulic attributes require review before the benchmark defaults can be used. The mapping records each modeled conduit-end elevation and slope. Execution reports missing or nonfinite engine values as errors and obtains reporting velocities from the SWMM binary.

Each run used the same 40 mm synthetic storm over 81 cells and 4.808 km², 76 modeled nodes and 45 conduits. The benchmark assumes a 1 m circular section, Manning’s n of 0.013, a 1 m ground-to-invert offset, and closed boundaries in 30 linked components. The 30 s wet-weather runoff step and five-minute reporting interval stayed fixed. Only the maximum routing step varied. The binary reached the intended one-hour end in each run. Live CSV sampling covers eleven times through minute 55.

| Maximum routing step | Average actual step | Iterations/step | Nonconverging steps | Routing continuity error | External outflow m³ | Final routing storage m³ | Internal peak depth m |
|---|---:|---:|---:|---:|---:|---:|---:|
| 30 s | 4.16 s | 3.91 | 15.14% | +0.140% | 14,270 | 103,090 | 42.403 |
| 15 s | 3.98 s | 3.86 | 15.36% | +0.100% | 14,260 | 103,120 | 42.401 |
| 5 s | 3.08 s | 3.64 | 14.19% | +0.074% | 14,230 | 102,820 | 42.276 |

The report gave 192,320 m³ of precipitation against the area-based 192,318.785 m³. Runoff continuity was −0.143% in all three runs. External outflow and storage above use the rounded hectare-metre report column. At 30 s the sampled link flows ranged from −2.091 to +7.331 m³/s. Link `drn_l_00030` reached 9.333 m/s at a reporting time. Eight conduits triggered SWMM's minimum-drop warning. Node `drn_n_00033` led the nonconvergence table at all three steps. Link `drn_l_00042` was timestep-critical 83.35% of the time at 30 s. [30 s run](../data/runs/7bceb050-e2ae-4409-a5fe-8387d9b9e932/manifest.json) · [15 s run](../data/runs/cf05d6b6-e191-405e-b8bc-92c04873b9cb/manifest.json) · [5 s run](../data/runs/99ee98a7-f9e6-472b-bd17-715672b2fa5d/manifest.json)

The Phase 1 **18.67%** observation belongs to the coupled P6 run. Its archived report confirms that figure. Phase 1 recorded 14.98% and 9.71% at 15 s and 5 s, with native continuity errors of +0.711295%, +0.297092% and +0.075723% respectively across the three maxima. The fresh standalone P5 runs show better aggregate continuity at shorter steps, but the 15 s case has slightly more nonconverging steps than the 30 s case. The 5 s case still has 14.19%. The configured 30 s maximum was retained. [Phase 1 comparison](../NEERKAWACH_PHASE_1_FINAL_CLOSURE.md) · [Archived coupled engine report](../data/coupling/results/bellandur_coupled.rpt)

At 30 s the five-minute peak at `drn_n_00044` was 40.327 m. Six assumed subcatchments covering 35.614 ha feed its closed component. The 100 m² assumed ponding area and terminal boundary strongly affect this result. The peak, signed flows and local timing have no observational validation. Missing outlet surveys, inlet connectivity, conduit sections and receiving-water stage prevent a defensible physical-capacity estimate.

## Tests and reproduction

Commands below use PowerShell in the repository root, except for the explicitly identified backend commands. The named pytest base directories identify the actual executions. Use new empty base paths on replay because pytest clears its base directory.

```powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
& $py scripts/validate_p1.py
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/phase3-owner-isolated scripts/data/test_spatial_runoff.py -q
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/phase3-user-isolated scripts/data/test_spatial_runoff.py -q --tb=short
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/phase3-final-isolated scripts/data/test_spatial_runoff.py scripts/data/test_historical_p3_rainfall.py scripts/data/test_surface_routing.py scripts/data/test_spatial_rainfall.py scripts/data/test_temporal_rainfall.py scripts/data/test_rainfall_archive.py scripts/data/test_dem_registration.py scripts/data/test_working_terrain.py scripts/data/test_run_manifest.py scripts/data/test_water_budget.py scripts/data/test_mosdac_rainfall.py scripts/data/test_drainage_network.py scripts/data/test_swmm.py -q -ra
```

| Execution | Passed | Failed or externally blocked | Skipped |
|---|---:|---|---:|
| P1 read-only foundation checks | 9 | 0 | 0 |
| Final focused suite, archive owner | 20 | 0 | 0 |
| Final focused suite, user account | 19 | 1 historical fixture blocked by WinError 5. Pytest classifies it as failed. | 0 |
| Final combined P1–P5 regression, archive owner | 163 | 0 | 0 |

The baseline owner run passed all 18 original focused tests. Before isolating the synthetic fixture, the expanded suite on the user account had 18 passes and two setup errors. An early combined invocation used an absent scratch parent and returned 74 passes and 41 setup errors. After creating the parent, that P1–P3 selection passed all 115 tests. The final combined suite reported 20 pending deprecation warnings about Affine multiplication.

Supplementary read-only backend tests from `backend/` passed all 34 cases in the following order. When `tests/test_rainfall_sources.py` was collected first, pytest stopped with one collection error in the existing circular import between `app.rainfall_sources` and `app.rainfall.resolver`. The standalone import-order issue remains outside the changed modeling files.

```powershell
& $py -m pytest -p no:cacheprovider --basetemp=../data/tmp/phase3-backend-normal tests/test_drainage.py tests/test_rainfall_coverage.py tests/test_rainfall_integration.py tests/test_rainfall_parsers.py tests/test_rainfall_sources.py -q -ra
& $py -m pytest -p no:cacheprovider --basetemp=../data/tmp/phase3-backend-final tests/test_rainfall_sources.py tests/test_rainfall_parsers.py tests/test_rainfall_integration.py tests/test_rainfall_coverage.py tests/test_drainage.py -q -ra
```

The following model commands reproduce the verification sequence. UUIDs below identify the reported run. A new preparation or P4 audit prints a new UUID.

```powershell
& $py scripts/data/acquire_surface_sources.py
$parameters = & $py scripts/data/prepare_surface_parameters.py
& $py scripts/data/run_surface_routing.py --surface-parameters $parameters
& $py scripts/data/run_surface_routing.py --surface-parameters $parameters --temporal-manifest data/rainfall/temporal/068d3d77a49c5602/manifest.json --event bellandur_2022-09-01
& $py scripts/data/verify_surface_parameters.py --synthetic-run data/runs/291c990a-d156-428f-9fcb-95f0c3d704c5 --historical-run data/runs/99242846-584b-4e65-bbf7-d75196f585d5
& $py scripts/data/build_drainage_network.py --validate-only
foreach ($step in 30,15,5) {
    & $py scripts/data/run_swmm.py --p4-run 2277279d-af8a-44d3-8e79-c69d8a378ae3 --routing-step $step
}
```

All recorded inputs and outputs of the six linked run manifests matched independent SHA-256 recomputation. The synthetic and historical P3 manifests contain 32 and 244 outputs, P4 contains three, and each P5 run contains 20.

## Changed files

| File | Change |
|---|---|
| `scripts/data/process_temporal_rainfall.py` | Atomic temporal publication with destination-inherited access rules. |
| `scripts/data/acquire_surface_sources.py` | Independent indexed archives beside legacy data and verification of cached tile selections. |
| `scripts/data/prepare_surface_parameters.py` | Verify the provider VRT selection before preparing soil products. |
| `scripts/data/spatial_runoff.py` | Accept binary zero flags, validate provenance against all scenario bands, and reconcile manifest class counts. |
| `scripts/data/test_spatial_runoff.py` | Regress both unsupported-soil classes and isolate synthetic setup from the historical archive. |
| `docs/spatial-runoff.md` | Record actual VRT coverage and the verification result. |
| `scripts/data/build_drainage_network.py` | Validate P4 geometry, references, metric attributes, topology and provenance. Publish an audited snapshot. |
| `scripts/data/build_swmm_model.py` | Validate P4 inputs and serialized model references, label assumed boundaries, check configuration, and record modeled conduit slopes. |
| `scripts/data/run_swmm.py` | Execute in a fresh run directory, support pinned P4 snapshots, extract engine velocities and convergence diagnostics, and verify completion. |
| `config/swmm_model.json` | Identify the existing benchmark boundary explicitly. |
| `scripts/data/test_drainage_network.py`, `scripts/data/test_swmm.py` | Exercise malformed inputs, snapshot integrity, actual execution, deterministic preparation and numerical reporting. |
| `docs/drainage-network.md`, `docs/swmm-hydraulic-model.md` | Document the validated network, boundary evidence, outputs and replay commands. |
| `docs/phase-3-task-3.4-3.5.md` | New verification report. |
