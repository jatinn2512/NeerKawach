# Task 3.4 final verification

**Verdict: COMPLETE.** The focused soil and runoff suite passed 20/20 under `Thinkbook16\jxtro`. Both standalone spatial P3 runs and the historical and synthetic regressions passed under that account.

## Archive access and integrity

The archive publisher formerly renamed products out of a Python 3.13 private Windows temporary directory. The resulting directory retained a protected ACL owned by `Thinkbook16\CodexSandboxOffline`. The same issue affected mapped input files needed after the temporal manifest was opened.

The archive owner used the publisher's copy mode. It stages file contents beneath an ordinary sibling directory with inherited permissions, verifies the manifest and member hashes, then publishes the snapshot by rename. Mapped inputs keep their original relative layout in a separate checksummed directory. Replaying the copy resolves those inputs there. Synthetic tests have their own DEM, terrain, parameter and storm inputs and require no historical bundle.

The original and replay directories contain the same 13 files. The 12 products match the manifest and the manifest itself has SHA-256 `068d3d77a49c5602eb9e163e3e45e2a6e60cfeeaf7fac842b5cf1194af7469e9`. The publisher checked all 11 mapped input copies against their source bytes and archived hashes. On the final audit, the owner compared all 13 temporal files again and confirmed the original ACL was still protected. The user account independently read and hashed the replay manifest, all 12 products and all 11 mapped inputs. The replay directory has ACL inheritance enabled. [Accessible manifest](../data/rainfall/temporal_replay/068d3d77a49c5602/manifest.json)

## Execution

Commands below use PowerShell from the repository root. Publication ran under the archive owner. The tests, standalone P3 runs and independent spatial audit ran as `Thinkbook16\jxtro`.

```powershell
$py = 'C:\Users\jxtro\AppData\Local\Programs\Python\Python313\python.exe'
& $py scripts/data/process_temporal_rainfall.py --copy-from data/rainfall/temporal/068d3d77a49c5602

whoami
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/task36-user-soil scripts/data/test_spatial_runoff.py -q --tb=short
& $py -m pytest -p no:cacheprovider --basetemp=data/tmp/task36-user-p3 scripts/data/test_historical_p3_rainfall.py scripts/data/test_surface_routing.py -q --tb=short
$parameters = 'data/landcover/processed/dcb7cd05-0f1f-44a6-ac8b-0bd5b123adf4/manifest.json'
$temporal = 'data/rainfall/temporal_replay/068d3d77a49c5602/manifest.json'
& $py scripts/data/run_surface_routing.py --surface-parameters $parameters
& $py scripts/data/run_surface_routing.py --surface-parameters $parameters --temporal-manifest $temporal --event bellandur_2022-09-01
& $py scripts/data/verify_surface_parameters.py --synthetic-run data/runs/d2e57949-2b1f-4ad4-b537-cc8abfdca24a --historical-run data/runs/8330b12d-4da0-499c-8098-e63920c7764a
```

The focused suite passed 20 tests with three warnings. The P3 historical and synthetic regression suite passed 36 with 11 warnings. The independent audit read the source rainfall and parameter rasters, verified frame masks and maxima, and recomputed the water budget.

| P3 spatial run | Steps | Rainfall m³ | Infiltration m³ | Final surface storage m³ | Peak depth m | Max independent residual m³ |
|---|---:|---:|---:|---:|---:|---:|
| [Synthetic storm](../data/runs/d2e57949-2b1f-4ad4-b537-cc8abfdca24a/manifest.json) | 12 | 320,904.000 | 56,153.358 | 264,750.642 | 1.678244 | 6.985 × 10⁻¹⁰ |
| [September 2022 event](../data/runs/8330b12d-4da0-499c-8098-e63920c7764a/manifest.json) | 228 | 34,897.796564 | 16,582.467 | 18,315.330 | 0.572984 | 2.256 × 10⁻¹⁰ |

A separate SHA-256 audit under the user account matched all 6 recorded inputs and 33 outputs for the synthetic run, and all 53 inputs and 245 outputs for the historical run.

SoilGrids supports 4,842 of 8,914 valid terrain cells. The other 4,072 are genuine provider NoData. Zero cells fall outside the acquired tiles and 301 cells are DEM NoData. The primary scenario assigns zero infiltration credit to unsupported soil on 2.272 km² of pervious land. This is a modeling choice. Site infiltration remains unknown there. For the historical event, the rainfall-limited missing-soil bound would admit an additional 9,736.112 m³. Soil texture and land cover remain gridded estimates. [Parameter bundle and provenance](../data/landcover/processed/dcb7cd05-0f1f-44a6-ac8b-0bd5b123adf4/manifest.json)
