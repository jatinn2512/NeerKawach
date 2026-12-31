# Phase 4, Task 4.5: Alternative Route Validation

**Verdict: COMPLETE (for modeled network, passability, geometry, and policy validation).** The existing P8 directed router and Task 4.4 `PassabilityRouter` (`scripts/data/route_flood_safe.py` and `scripts/data/passability_routing.py`) were validated without creating a duplicate routing engine across 37 run-backed Bellandur evaluations (the 7 published Task 4.4 runs, 29 additional scenario/OD comparison runs, and 1 deterministic CLI replay) plus controlled end-to-end fixtures. Field-observed street depths, live traffic, and physical road closures remain unavailable, so no route is claimed guaranteed safe.

## Summary of validation findings

1. **Existing implementation reused:** `scripts/data/route_flood_safe.py` (`load_graph`, `DirectedRouter`, `haversine_m`, `polyline_length_m`) and `scripts/data/passability_routing.py` (`PassabilityRouter`, `snapshot`, `validate_policy`, `route_run`) enforce directed adjacency, 5 cm endpoint geometry orientation, snap tolerance, passability exclusions/penalties, and provenance manifests.
2. **Gaps discovered in prior Task 4.4 verification:**
   - All 7 previously published Task 4.4 runs tested a single OD pair (`OD1`) whose baseline path never crossed an `Impassable` road (`0` impassable segments in synthetic runs, and completely identical `Passable` paths in all 3 historical runs).
   - No reusable independent route verifier existed (Task 4.4 relied on a one-off inline hash/exclusion check).
   - `scripts/data/test_passability_routing.py` lacked end-to-end tests for multi-edge alternative detours, depth-driven vs proportion-driven restricted penalties, `route_run(..., policy_path=...)` policy overrides with `unknown_policy="penalize"` and `restricted_policy="exclude"`, `oneway="-1"` constraints, `no_route` GeoJSON/manifest contracts, and Bellandur one-way/detour checks.
   - All 1,445 physical segments in the 6 Bellandur Task 4.3 datasets have `coverage="full"` and `Unknown=0`; therefore unknown-road and partial-coverage routing policies are exercised through controlled end-to-end fixtures rather than Bellandur runs.
3. **Ten-point route validation (`scripts/data/verify_passability_routing.py`):** Verified independently across all 37 runs:
   - Origin/destination nearest-node snapping within `snap_tolerance_m` (500 m) and endpoint matching.
   - Directed edge sequence continuity (`edge.target == next_edge.source`) and 1-to-1 `ordered_segments` alignment with Task 4.3 states.
   - One-way enforcement (57 `oneway=yes` edges in Bellandur have no `_reverse` edge; 1,388 bidirectional segments have 2,776 directed edges; 2,833 edges total, 0 geometry issues).
   - GeoJSON `LineString`/`Point` geometry match against ordered edge geometries and segment/edge IDs (`includes_snap_connectors=False`).
   - Independent Haversine polyline length and modeled `route_cost` recomputation, plus independent Dijkstra optimality verification.
   - Impassable exclusion (cannot be traversed by `flood_aware` under any policy), unknown-road policy enforcement (`exclude` by default; `penalize` retains `Unknown` status and warnings), restricted penalty calculation, explicit `no_route` / `no_flood_aware_route` reachability checks, and byte-identical deterministic replay (`37d4f100-7694-41fe-b9c7-0ee5bd7f9028` == `1cb91a57-a96c-45d0-bdb9-effcca49ae7c`).

## Representative Bellandur baseline comparisons

Each run uses `config/passability_routing.json` (`restricted_policy="penalize"`, `restricted_penalty_factor=10.0`, `unknown_policy="exclude"`, `unknown_cost_multiplier=11.0`). All 37 runs have `coverage="full"` on every traversed segment (`Unknown=0`, incomplete coverage `0`).

| OD / Corridor | Scenario & Scope | Status | Baseline (edges, dist m, flood m, max d m, R / I) | Flood-aware (edges, dist m, cost, flood m, max d m, R / I) | Avoided | Run Manifest |
|---|---|---|---|---|---|---:|---|
| `OD1` P8 standard (`263870522` → `7331214986`) | Syn P3 `event_max` | `ok` | R: 95, 2,560.83 m, 235.42 m, 0.2150 m, 12R / 0I | R: 97, 2,574.43 m, 5,695.15, 205.42 m, 0.2098 m, 10R / 0I | 2 | [Manifest](../data/runs/9c72be58-b0b2-4b4f-acd4-172c254c8ac9/manifest.json) |
| `OD1` P8 standard | Syn P6 ver `event_max` | `ok` | R: 95, 2,560.83 m, 235.42 m, 0.2150 m, 12R / 0I | R: 97, 2,574.43 m, 5,695.15, 205.42 m, 0.2098 m, 10R / 0I | 2 | [Manifest](../data/runs/cfae710f-698f-433d-b173-f1d4df683868/manifest.json) |
| `OD1` P8 standard | Syn P6 ver `00:50:00Z` | `ok` | R: 95, 2,560.83 m, 205.90 m, 0.2073 m, 11R / 0I | R: 97, 2,574.43 m, 5,028.39, 175.90 m, 0.2073 m, 9R / 0I | 2 | [Manifest](../data/runs/6b9746c8-a562-413e-88c2-a6096f0609b5/manifest.json) |
| `OD1` P8 standard | Syn P6 prov `event_max` | `ok` | R: 95, 2,560.83 m, 235.42 m, 0.2150 m, 12R / 0I | R: 97, 2,574.43 m, 5,695.15, 205.42 m, 0.2098 m, 10R / 0I | 2 | [Manifest](../data/runs/771d3c09-032b-4786-8ba5-940fe9d562f7/manifest.json) |
| `OD1` P8 standard | Hist P3 / P6 ver / P6 prov `event_max` | `ok` | P: 95, 2,560.83 m, 0.00 m, 0.0084 m, 0R / 0I | P: 95, 2,560.83 m, 2,560.83, 0.00 m, 0.0084 m, 0R / 0I | 0 | [P6 ver](../data/runs/f6c65d60-82b5-4481-a8de-2e1dab530e74/manifest.json) |
| `OD2` SE detour (`302501890` → `7262830509`) | Syn P3 `event_max` | `ok` | I: 39, 901.62 m, 91.69 m, 0.5064 m, 1R / 6I | P: 34, 1,033.91 m, 1,033.91, 0.00 m, 0.0293 m, 0R / 0I | 7 | [Manifest](../data/runs/683b62aa-9516-43cd-83a7-40e44da402e9/manifest.json) |
| `OD2` SE detour | Syn P6 ver `event_max` | `ok` | I: 39, 901.62 m, 91.69 m, 0.5064 m, 1R / 6I | P: 34, 1,033.91 m, 1,033.91, 0.00 m, 0.0293 m, 0R / 0I | 7 | [Manifest](../data/runs/392f450b-9d95-4476-b1b2-3df86f7f39e9/manifest.json) |
| `OD2` SE detour | Syn P6 ver `00:50:00Z` | `ok` | I: 39, 901.62 m, 61.69 m, 0.3991 m, 4R / 2I | P: 34, 1,033.91 m, 1,033.91, 0.00 m, 0.0138 m, 0R / 0I | 6 | [Manifest](../data/runs/e258b11a-d1e0-4641-b27d-8d93b4592eb3/manifest.json) |
| `OD2` SE detour | Syn P6 prov `event_max` | `ok` | I: 39, 901.62 m, 91.69 m, 0.5064 m, 1R / 6I | P: 34, 1,033.91 m, 1,033.91, 0.00 m, 0.0293 m, 0R / 0I | 7 | [Manifest](../data/runs/58e5c570-923a-4b74-9b8b-55be9819726b/manifest.json) |
| `OD2` SE detour | Hist P6 ver `event_max` | `ok` | P: 39, 901.62 m, 0.00 m, 0.0425 m, 0R / 0I | P: 39, 901.62 m, 901.62, 0.00 m, 0.0425 m, 0R / 0I | 0 | [Manifest](../data/runs/211758ac-a517-47bc-b2f9-37688fdea050/manifest.json) |
| `OD3` Cross-Bellandur (`10001896986` → `13254533502`) | Syn P3 `event_max` | `ok` | I: 93, 2,821.60 m, 502.39 m, 1.1115 m, 14R / 16I | R: 92, 2,838.02 m, 7,981.63, 439.97 m, 0.1705 m, 22R / 0I | 30 | [Manifest](../data/runs/9fdb4d5f-0ebd-4cc0-a06e-a6646f31324d/manifest.json) |
| `OD3` Cross-Bellandur | Syn P6 ver `event_max` | `ok` | I: 93, 2,821.60 m, 502.39 m, 1.1115 m, 14R / 16I | R: 92, 2,838.02 m, 7,981.63, 439.97 m, 0.1705 m, 22R / 0I | 30 | [Manifest](../data/runs/37d4f100-7694-41fe-b9c7-0ee5bd7f9028/manifest.json) |
| `OD3` Cross-Bellandur | Syn P6 ver `00:50:00Z` | `ok` | I: 93, 2,821.60 m, 502.39 m, 1.0990 m, 14R / 16I | R: 92, 2,838.02 m, 7,007.36, 380.15 m, 0.1065 m, 19R / 0I | 30 | [Manifest](../data/runs/197ddba0-0290-4d80-ba42-4c070dfef164/manifest.json) |
| `OD3` Cross-Bellandur | Syn P6 prov `event_max` | `ok` | I: 93, 2,821.60 m, 502.39 m, 1.1103 m, 14R / 16I | R: 92, 2,838.02 m, 7,981.62, 439.97 m, 0.1705 m, 22R / 0I | 30 | [Manifest](../data/runs/db444e20-1721-4fff-a41d-b35c966dd578/manifest.json) |
| `OD3` Cross-Bellandur | Hist P3 `event_max` | `ok` | R: 93, 2,821.60 m, 56.07 m, 0.1125 m, 4R / 0I | P: 92, 2,838.02 m, 2,838.02, 0.00 m, 0.0084 m, 0R / 0I | 4 | [Manifest](../data/runs/1a33b2ea-28b9-4e9c-916b-eb773f66103e/manifest.json) |
| `OD3` Cross-Bellandur | Hist P6 ver `event_max` | `ok` | R: 93, 2,821.60 m, 56.07 m, 0.1125 m, 4R / 0I | P: 92, 2,838.02 m, 2,838.02, 0.00 m, 0.0084 m, 0R / 0I | 4 | [Manifest](../data/runs/bf9e5fa1-8bbb-4408-b2d3-1a65a94a6d81/manifest.json) |
| `OD3` Cross-Bellandur | Hist P6 ver `14:15:00Z` | `ok` | R: 93, 2,821.60 m, 56.07 m, 0.1093 m, 4R / 0I | P: 92, 2,838.02 m, 2,838.02, 0.00 m, 0.0065 m, 0R / 0I | 4 | [Manifest](../data/runs/85761f62-d31a-4ff5-942d-a19b145a06c0/manifest.json) |
| `OD3` Cross-Bellandur | Hist P6 prov `event_max` | `ok` | R: 93, 2,821.60 m, 56.07 m, 0.1125 m, 4R / 0I | P: 92, 2,838.02 m, 2,838.02, 0.00 m, 0.0084 m, 0R / 0I | 4 | [Manifest](../data/runs/463f3fdd-eee1-4d12-b85b-b6826d09984d/manifest.json) |
| `OD4` Hist detour (`10839118511` → `13254533637`) | Hist P3 / P6 ver / P6 prov `event_max` | `ok` | R: 77, 2,328.48 m, 56.07 m, 0.1125 m, 4R / 0I | P: 86, 2,869.94 m, 2,869.94, 0.00 m, 0.0084 m, 0R / 0I | 4 | [P6 ver](../data/runs/eef77fb6-86b9-41e3-956a-ac045e1a9821/manifest.json) |
| `OD4` Hist detour | Hist P6 ver `14:15:00Z` | `ok` | R: 77, 2,328.48 m, 56.07 m, 0.1093 m, 4R / 0I | P: 86, 2,869.94 m, 2,869.94, 0.00 m, 0.0010 m, 0R / 0I | 4 | [Manifest](../data/runs/4bebc19b-d5e5-47d3-8f4c-5333e878e953/manifest.json) |
| `OD4` Hist detour | Syn P6 ver `event_max` | `no_flood_aware_route` | I: 77, 2,328.48 m, 648.07 m, 1.1115 m, 26R / 10I | None | 36 | [Manifest](../data/runs/4239898d-4569-4c0d-8222-c3d7cb1227cf/manifest.json) |
| `OD5` Boundary track (`10839118512` → `clip:77.6700000:12.9310007`) | Hist P3 / P6 ver `event_max` | `no_flood_aware_route` | I: 1, 220.65 m, 30.01 m, 0.3176 m, 0R / 1I | None | 1 | [P6 ver](../data/runs/1528cfc8-8784-4804-a97f-725f46e6b485/manifest.json) |
| `OD5` Boundary track | Hist P6 prov `event_max` | `ok` | R: 1, 220.65 m, 30.01 m, 0.2867 m, 1R / 0I | R: 1, 220.65 m, 2,329.21, 30.01 m, 0.2867 m, 1R / 0I | 0 | [Manifest](../data/runs/42d63d15-fbd7-4945-9c17-8c4cfae29a60/manifest.json) |
| `OD6` Flood-isolated (`10001896986` → `13254533822`) | Syn P3 / P6 ver `event_max` | `no_flood_aware_route` | I: 48, 1,305.48 m, 87.86 m, 0.6267 m, 8R / 1I | None | 9 | [P6 ver](../data/runs/fff93f50-d2ba-4830-b3ea-96a506c2cefe/manifest.json) |
| `OD6` Flood-isolated | Hist P6 ver `event_max` | `ok` | P: 48, 1,305.48 m, 0.00 m, 0.0052 m, 0R / 0I | P: 48, 1,305.48 m, 1,305.48, 0.00 m, 0.0052 m, 0R / 0I | 0 | [Manifest](../data/runs/0585106e-6d69-4144-9945-7f6bf722df8e/manifest.json) |
| `OD7` One-way forward (`12101076195` → `clip:77.6500000:12.9252156`) | Hist P6 ver `event_max` | `ok` | P: 1, 4.60 m, 0.00 m, 0.0000 m, 0R / 0I | P: 1, 4.60 m, 4.60, 0.00 m, 0.0000 m, 0R / 0I | 0 | [Manifest](../data/runs/86f291f8-e5b2-4a8e-9bf4-63ccb9a9f994/manifest.json) |
| `OD7` One-way reverse (`clip:77.6500000:12.9252156` → `12101076195`) | Hist P6 ver `event_max` | `no_route` | None | None | 0 | [Manifest](../data/runs/a591f0ef-b6ca-4e67-8041-391ca7cab8be/manifest.json) |
| `OD7b` One-way loop fwd (`263870522` → `11234065370`) | Syn P6 ver `event_max` | `ok` | P: 3, 97.55 m, 0.00 m, 0.0206 m, 0R / 0I | P: 3, 97.55 m, 97.55, 0.00 m, 0.0206 m, 0R / 0I | 0 | [Manifest](../data/runs/6b5c119b-0504-4d8a-8e18-8e1cc61425b4/manifest.json) |
| `OD7b` One-way loop rev (`11234065370` → `263870522`) | Syn P6 ver `event_max` | `no_flood_aware_route` | I: 13, 295.76 m, 97.46 m, 0.4240 m, 1R / 3I | None | 4 | [Manifest](../data/runs/66b4aafb-9e0e-425f-82da-ff89f1f27150/manifest.json) |
| `OD8` Legacy demo OD (`10001896986` → `3696377123`) | Syn P6 ver `00:50:00Z` | `ok` | P: 31, 1,280.75 m, 0.00 m, 0.0000 m, 0R / 0I | P: 31, 1,280.75 m, 1,280.75, 0.00 m, 0.0000 m, 0R / 0I | 0 | [Manifest](../data/runs/25808ead-be14-4e23-b22b-c7904070f7c6/manifest.json) |

Additional verified manifests from the matrix: `OD4` Hist P3 ([`1f98340d`](../data/runs/1f98340d-c2f8-4326-bcaf-6bcc0a2a29e4/manifest.json)), `OD4` Hist P6 prov ([`a2f67702`](../data/runs/a2f67702-f6f8-4184-bb9f-5d8ee7a26f85/manifest.json)), `OD5` Hist P3 ([`73baf748`](../data/runs/73baf748-2885-4906-a848-c1e75d1e92f6/manifest.json)), `OD6` Syn P3 ([`7683965e`](../data/runs/7683965e-e32b-4217-8e9e-7f3b01ee0273/manifest.json)), `OD1` Hist P3 ([`a6b4967d`](../data/runs/a6b4967d-dd48-4985-a45a-3ba623cd3e1b/manifest.json)), `OD1` Hist P6 prov ([`f130a2c5`](../data/runs/f130a2c5-ddfb-400a-8ef3-b7b5e5b85db6/manifest.json)), and `OD3` Syn P6 ver replay ([`1cb91a57`](../data/runs/1cb91a57-a96c-45d0-bdb9-effcca49ae7c/manifest.json)).

## Verification commands and observed results

| Check | Command | Observed Result |
|---|---|---|
| P1 input validation | `scripts/validate_p1.py` | 9 passed |
| Independent P7 verification | `scripts/data/verify_inundation.py` (6 benchmark runs) | 6 runs verified (724 states, 1,514 outputs) |
| Independent route verification | `scripts/data/verify_passability_routing.py` (37 runs) | 37 runs verified (`All verified: True`) |
| Focused Phase 4 + P8 suite | `pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/t45-focused-final scripts/data/test_road_geometry.py scripts/data/test_routing.py scripts/data/test_road_flood_interface.py scripts/data/test_road_flood_impact.py scripts/data/test_road_passability.py scripts/data/test_passability_routing.py` | 55 passed in 30.52 s (245 warnings; 0 failed, 0 skipped) |
| Full `scripts/data` suite | `pytest -q -rs --tb=short -p no:cacheprovider --basetemp=data/tmp/t45-data-final scripts/data` | 276 passed, 2 failed, 4 errors in 110.88 s (403 warnings). All 6 failures/errors are pre-existing `PermissionError` on `data/rainfall/mapped/mosdac_insat3dr/latest.json` and `data/rainfall/mapped/imd_ncmrwf_gpm_merged_daily/latest.json` due to protected file ACLs in the sandbox. |
| Backend regression suite | `pytest -q -rs --tb=short -p no:cacheprovider --basetemp=../data/tmp/t45-backend-final tests` (from `backend/`) | 55 passed in 3.35 s (0 failed, 0 skipped) |

## Remaining assumptions and limitations

- Flood passability uses 30 m modeled surface-water depths along OSM road centrelines (`all_touched` / cell-chord partitions) and provisional cutoffs (`0.05 m` restricted, `0.30 m` impassable); road-deck elevations, bridge/underpass clearances, vehicle class, live traffic, and physical field closures are not modeled.
- No field-observed road flood depths or road closure records exist in `data/validation/` to calibrate or empirically verify safety thresholds.
- Frame routes evaluate a single frozen snapshot and `event_maximum` evaluates the cellwise event envelope; dynamic along-trip time evolution is not modeled.
- All 1,445 Bellandur segments in the 6 benchmark Task 4.3 assessments had full spatial coverage (`Unknown=0`), so `Unknown` and partial-coverage policies are validated via controlled end-to-end fixtures.
- In `DirectedRouter.route()` (`scripts/data/route_flood_safe.py`), `avoided_flooded_segments` computes `baseline_affected - flood_edges`; when `status="no_flood_aware_route"`, `flood_edges` is empty so `avoided_flooded_segments` reports all baseline affected segments even though no flood-aware route exists.
- The backend `POST /api/routes` service (`backend/app/services/routing.py`) still invokes the P8 legacy `create_engine()` over whole-way `data/inundation/roads/` CSVs rather than Task 4.4 `passability_routing.py`.
