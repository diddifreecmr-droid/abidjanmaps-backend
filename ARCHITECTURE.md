# Architecture — abidjanmaps-backend

> Inside view of this module. Read this before touching code.
> Last checked against code: 2026-12-09 (branch feat/184-request-correlation). Anything not checked is marked "not verified".
> Last checked against code: 2026-11-24 (commit 0235474). Anything not checked is marked "not verified".

## 1. Purpose
DiddiMap (AbidjanMaps) is the map and routing service of DiddiFree. It computes routes with OSRM, returns a simple XOF price estimate, searches local places and roads in PostGIS, scores route alternatives with local data (roads, route reports), and collects GPS traces ("map-traces") to produce map insights.
It does NOT own rides, drivers, final ride prices or payments (DiddiGo, DiddiPay), and it does not own DiddiFreeID users. It has its own small local user table for map contributors and admins.

## 2. Stack
- Language: Python >= 3.11 (`backend/pyproject.toml`); the Docker image uses Python 3.12 (`backend/Dockerfile`).
- Framework: FastAPI + uvicorn, one process, modular monolith (`backend/app/main.py`).
- Database: PostgreSQL 16 + PostGIS (`postgis/postgis:16-3.5`), SQLAlchemy 2 async + asyncpg, GeoAlchemy2.
- Migrations: Alembic (`backend/alembic/`), run at container start in the Portainer and local-override compose files.
- Routing engine: OSRM (`osrm-routed`, MLD algorithm, file `ivory-coast-latest.osrm`), called over HTTP with `httpx.AsyncClient`.
- Auth: PyJWT (local HS256 user tokens; RS256 service tokens through JWKS), Argon2 password hashing with `pwdlib`.
- OSM import: `osmium` (`backend/scripts/import_osm_base.py`).
- No Redis, no queue, no event bus, no background worker.
- Tooling: pip + `backend/requirements.txt` (unpinned), pytest. No CI workflow in the repo (no `.github/` folder).

## 3. Layout
All code is under `backend/`. The repo root only holds compose files and docs.

| Path | What lives there |
|---|---|
| `backend/app/main.py` | App creation, CORS regex, request-id/timing middleware, error handlers, mount of everything under `/api/v1`. |
| `backend/app/bootstrap/api.py` | Assembles all module routers. No business rules. |
| `backend/app/modules/routing/` | Route calculation, OSRM client, coverage box, price, alternatives, scoring, PostGIS enrichment. |
| `backend/app/modules/heatmap/` + `backend/app/worker/heatmap.py` | Cross-service demand and supply heatmap (ticket 368): batch validation, consumer of the geo activity streams, storage, roll-up, `GET /heatmap`. The worker is a second container (`heatmap-worker`) of the stack. |
| `backend/app/modules/map_data/` | Roads, places, aliases, their history, addresses (house number + street points, ticket 386), geocoding search/autocomplete/reverse, taxonomies. |
| `backend/app/modules/local_enrichment/` | Route reports (field signals) and their validate/reject workflow. |
| `backend/app/modules/journeys/` | GPS traces ("map-traces"), positions, trace analysis, map-trace insights. Also the DiddiGo S2S trace endpoints. |
| `backend/app/modules/zones/` | Zones (service areas, no-go, regions): PostGIS polygons, H3 cells, admin editing, point lookup. Source of truth for zones of the whole product. |
| `backend/app/modules/users/` | Local accounts, login, HS256 JWT, role checks (`get_current_user`, `require_admin`). |
| `backend/app/modules/integrations/presentation/auth.py` | Service-to-service (S2S) token check for DiddiGo. |
| `backend/app/shared/` | Settings, DB session, logging, health endpoints, error catalog, exception handlers, `VehicleContext`. |
| `backend/alembic/versions/` | 14 migration files (2026-07-24 to 2026-12-09). |
| `backend/scripts/` | CLI helpers: `create_user.py`, `import_osm_base.py`, `seed_phase2.py`, `generate_service_token.py`, staging checks (`validate_staging.py`, `check_*.py`). |
| `backend/tests/` | 18 test files, about 86 tests. One PostGIS integration test in `tests/integration/`. |
| `docker-compose.yaml`, `docker-compose.override.yaml`, `docker-compose.portainer.yaml` | Local stack, dev override (reload + migrations), Portainer stack. |
| `backend/ARCHITECTURE.md` | Older French design note (module rules, publication workflow, vehicle profiles). Still useful; this root file is the agent map. |
| Root `*.md`, `guide.txt` | Frontend briefs, phase status, deployment, testing and field-test guides, error catalog (French). |
| `fixLog.txt`, `debug.log` | Tracked log leftovers. Not code. |

## 4. Layers and rules
Each module is a vertical slice: `presentation/` (routers, schemas) → `application/` (use cases, ports, services) → `domain/` (entities, taxonomy) ← `infrastructure/` (SQLAlchemy models, repositories, OSRM, security).
- A module must not reach into another module's internals; it goes through a port or DTO (`backend/ARCHITECTURE.md`).
- Each module owns its ORM models. `shared` owns only `Base` and the session. Alembic imports all module models into one metadata (`backend/alembic/env.py`).
- `backend/tests/test_architecture.py` enforces this: the exact set of 11 tables, model ownership per module, and no old horizontal packages (`app.domain`, `app.application`, `app.infrastructure`, `app.presentation`).
- **Architecture guard (ticket 157, standard section 9).** `ruff check .` (config in `backend/pyproject.toml`: banned imports TID251, complexity 15, bare except, print, commented-out code) and `backend/tests/test_architecture.py` (static, no DB) check the layer rules. Known violations are listed in `backend/tests/architecture_baseline.txt` (3 lines today) and in the `baseline` block of `per-file-ignores`. A new violation fails; a fixed one must be removed from the list.
- Wiring is done with small FastAPI `Depends` factories inside each presentation file (for example `get_calculate_route_use_case` in `routing/presentation/route_api.py`). There is no central DI file and no lifespan.
- Errors: domain errors in `shared/domain/exceptions.py` are mapped to `{status, code, message}` in `shared/presentation/exception_handlers.py`. The public list of codes is `shared/presentation/error_catalog.py`.
- Known cross-module imports in presentation code: `journeys/presentation/api.py` imports the route-report workflow and repositories from `local_enrichment` and `map_data` (to convert an insight into a route report), and auth dependencies from `users` and `integrations`. The graph reports no import cycles.

## 5. Main flows
1. **Route + price** — `POST /api/v1/route`: `routing/presentation/route_api.py` → `CalculateRoute.execute` (`routing/application/use_cases/calculate_route.py`): profile check → coverage box (`routing/infrastructure/coverage/bounding_box_coverage.py`) → `OSRMRoutingEngine.calculate_route` (`routing/infrastructure/osrm/engine.py`) → `DefaultPricingService` (`routing/infrastructure/pricing/default_pricing_service.py`). No database. Auth only for `traffic=true`: `routing/presentation/traffic_access.py` checks a service token with scope `diddimap:routing:read` + `X-Client-ID` according to `TRAFFIC_TOKEN_MODE` (`off` | `log` default | `enforce`, ticket 380); `log` only warns `traffic.access outcome=would_refuse`. The answer also carries `traffic_free_flow_duration_s` + `traffic_delay_ratio` (both from one Google call: `duration` / `staticDuration`, ticket 484) with `traffic_source` and `traffic_measured_at` (stamped by the estimator at the call, kept inside the cached value) and `traffic_reason` (the estimator returns `TrafficUnavailable(reason)`, the cache keeps it for the short negative TTL; ticket 497) and, from the roads table, `toll_present` / `toll_amount_xof` (`routing/infrastructure/enrichment/toll_lookup.py`, flat `TOLL_AMOUNT_XOF`, null on failure or non-OSRM geometry; a 2 s timeout, the quote never fails because of it): `/route` now reads the database for this, only for the toll.
2. **Route proposals** — `POST /api/v1/routes/proposals` (and `/detail`): `routing/presentation/proposal_api.py` → `CalculateRoute.execute_with_alternatives` (OSRM with `alternatives=true`, max 3) → `RouteEnrichmentService` + `SQLAlchemyRouteEnrichmentRepository` (`routing/infrastructure/enrichment/postgis_repository.py`, `ST_DWithin` match with validated roads and reports) → `RouteScoringService` (`routing/application/services/route_scoring.py`) → ranked proposals. Incompatible alternatives stay visible with `eligible=false`.
3. **Place search** — `GET /api/v1/geocoding/search` and `/geocoding/autocomplete` (`map_data/presentation/geocoding_api.py`), `GET /places/search`, `GET /roads/search` → `SQLAlchemyPlaceRepository` / `SQLAlchemyRoadRepository`. Optional `bias_lat` + `bias_lng` (must come together). Trigram and spatial indexes come from migration `20260825_0011`.
   **Reverse geocoding (ticket 385)** — `GET /api/v1/geocoding/reverse?lat&lng&radius_m&limit` (`map_data/presentation/reverse_geocoding_api.py`, mounted from `places_api.py` so the critical `geocoding_api.py` and app wiring stay untouched). Public. Returns an `address` (best case a real address point within 50 m from the `addresses` table, `precision: address`, with `house_number`; otherwise nearest landmark + street + commune, `precision` street | landmark | zone | none), `nearest_address`, nearest places (not rejected, with distance), nearest road, and `region` zones that contain the point (asked through `ZoneService.lookup`; `no_go` and `service_area` are never shown). `radius_m` default 100, max 500; `limit` default 3, max 10; nothing found is 200 with empty lists. Query: `nearby()` on the place and road repositories, GiST degree box then exact geography distance. Trap: `reverse_geocoding_api` imports helpers from `places_api`, which imports it last; import `places_api` first.
4. **Contribute and moderate map data** — `POST`/`PATCH /roads`, `/places`, `/route-reports` (user token) create or reset an item to `proposed`; `POST .../{id}/validate` and `/reject` (admin) → `UpdateRoad` / `UpdatePlace` (`map_data/application/use_cases/update_map_data.py`), `RouteReportWorkflow` (`local_enrichment/application/use_cases/manage_route_reports.py`). Changes are written to the history tables. Routing only reads `validated` items.
5. **GPS trace (user)** — `POST /map-traces/start` → `POST /map-traces/{id}/positions` (batch of 1 to 500) → `POST /map-traces/{id}/finish` → `POST /map-traces/{id}/analyze` → `JourneyService` (`journeys/application/use_cases/manage_journeys.py`) → `SQLAlchemyJourneyRepository`. Analysis computes distance, speed, quality score, detected events and a `recommendation`, then replaces the `proposed` insights for that analysis.
6. **GPS trace (DiddiGo, S2S)** — same four steps under `/api/v1/integrations/diddigo/map-traces/...` in `journeys/presentation/api.py`, guarded by `require_diddigo_service_client`. The trace is stored with `user_id = NULL`, `source_service`, `source_client_id`, `source_ride_id`. A caller only sees traces whose `source_client_id` equals its own client id; anything else answers `404 trace_not_found`.
7. **Insight review (admin)** — `GET /map-trace-insights[...]`, `POST /map-trace-insights/{id}/validate|reject|convert-to-route-report` → `JourneyService.review_insight`; conversion creates a route report through `RouteReportWorkflow`.

## 6. Data
- One PostgreSQL/PostGIS database, owned only by this repo. Default schema (no named schemas).
- Tables (from `__tablename__`, checked by `tests/test_architecture.py`):
  - map_data: `roads`, `places`, `road_history`, `place_history`, `addresses`.
  - heatmap: `geo_activity_raw` (14 days), `geo_activity_hourly` (1 year, res 8), `inbox_events` (event ids already processed, 14 days).
  - local_enrichment: `route_reports`, `route_report_history`.
  - journeys: `journeys`, `journey_positions`, `journey_analyses`, `map_trace_insights`.
  - users: `users`.
- Migrations: `backend/alembic/versions/`, linear chain from `20260724_0001` to `20260921_0012`. The DB URL comes from `DATABASE_URL` through settings, not from `alembic.ini`. `env.py` ignores tables it does not own (PostGIS/Tiger).
- `00f7654f2505_description_du_changement.py` is an empty migration that sits in the chain between `0001` and `0002`. Do not delete it.
- OSRM data files (`*.osrm*`, `*.pbf`) are not in git. They are mounted from the host (`./data/osrm` locally, `/opt/abidjanmaps/osrm` on the server).
- Base map content comes from an OSM import (`scripts/import_osm_base.py`, Abidjan bbox by default) and a small demo seed (`map_data/infrastructure/seed_data/phase2_roads.json`, loaded by `scripts/seed_phase2.py`).
- Postgres data lives in the Docker volume `postgis_data`. Removing it loses all map contributions and traces.

## 7. Run and test
Commands are taken from `README.md`, `docker-compose*.yaml` and `backend/pyproject.toml`. They were not executed during this check.

```powershell
# Full local stack (db, osrm, init-db, backend on port 8000). Needs OSRM files in .\data\osrm
docker compose up -d --build
curl http://127.0.0.1:8000/api/v1/health
# Apply migrations by hand if a table is missing
docker compose exec backend alembic upgrade head
# First admin account
docker compose exec backend python -m scripts.create_user --email admin@example.com --role admin

# Tests (from .\backend, in a virtualenv with the dev extras)
pytest
# Real PostGIS integration test (with rollback)
$env:RUN_POSTGIS_INTEGRATION = "1"; $env:DATABASE_URL = "<async postgres url>"
pytest tests/integration/test_patch_workflow_postgis.py

# Validation against a running backend (public checks by default)
docker compose --profile validation run --rm map-validation
```
- `docker-compose.override.yaml` is picked up automatically by `docker compose`: it mounts `./backend`, runs migrations and starts uvicorn with `--reload`.
- OpenAPI is served at runtime only: `/docs` and `/openapi.json`. No generated contract file is stored in the repo.
- Most tests use fake repositories and FastAPI dependency overrides; they do not need Postgres or OSRM (not verified for every test file).

## 8. Critical zones — ask before editing (proposed — human to confirm)
| Path | Why it is critical | What breaks if changed wrongly |
|---|---|---|
| `backend/app/modules/integrations/presentation/auth.py` | Verifies S2S tokens (RS256 via JWKS, issuer, audience, scope, `X-Client-ID`) and the legacy DiddiGo static token hash. | DiddiGo trace calls fail, or an unauthorised service can write traces. |
| `backend/app/modules/users/presentation/dependencies.py`, `backend/app/modules/users/infrastructure/security/jwt_token_service.py` | `get_current_user`, `require_admin`, local HS256 token issue/verify. `User` is the top graph god node (77 edges). | Every write and admin route; DiddiAdmin moderation. |
| `backend/app/modules/routing/presentation/route_api.py`, `backend/app/modules/routing/presentation/schemas.py` | Public contract of `POST /api/v1/route` (`status`, `route.distance_m`, `route.duration_s`, `route.geometry`, `price`). | DiddiGo quotes and DiddiSend quotes fail or get wrong distance. |
| `backend/app/modules/routing/infrastructure/pricing/default_pricing_service.py` | Money estimate in XOF returned to callers. | Wrong price shown wherever this estimate is used. |
| `backend/app/modules/routing/infrastructure/osrm/engine.py` | Only OSRM client; maps OSRM failures to error types. | All routing; error codes that callers retry on. |
| `backend/app/modules/journeys/presentation/api.py`, `backend/app/modules/journeys/presentation/schemas.py` | `/integrations/diddigo/map-traces/*` contract, trace ownership check, trace error codes, analysis response fields. | DiddiGo trace start/positions/finish/analyze; fare recalculation inputs in DiddiGo. |
| `backend/app/modules/map_data/presentation/geocoding_api.py` | `GET /geocoding/search` response shape read by DiddiGo (place search of the mobile app goes through it). | Place search in the super app. |
| `backend/app/shared/presentation/exception_handlers.py`, `backend/app/shared/presentation/error_catalog.py` | Error body shape and error codes for every endpoint. | Callers that branch on `code` (for example DiddiGo tolerates `trace_already_finished`). |
| `backend/alembic/versions/`, `backend/alembic/env.py` | Schema history. Migrations run automatically at container start. | A bad migration blocks startup on staging or damages map data. |
| `backend/app/shared/configuration/settings.py` | All env var names and defaults (auth secret, JWKS URL, fare parameters, coverage box). | Renaming a field silently drops a deployed variable; auth or prices change. |
| `backend/app/main.py`, `backend/app/bootstrap/api.py` | `/api/v1` prefix, router mounts, CORS origin regex. | Paths change for all consumers; browser clients blocked. |
| `docker-compose.portainer.yaml`, `docker-compose.yaml`, `backend/Dockerfile` | Portainer stack for staging (branch `staging`), startup command with migrations, OSRM data mounts, healthcheck. | Staging deployment fails or OSRM starts without data. |

An agent must NOT edit these without `critical_approved: yes` in the ticket (see `coord/PROTOCOL.md`).

## 9. Known debt and traps
- **Two different user systems.** DiddiMap user tokens are local HS256 tokens from `POST /api/v1/auth/login`. DiddiFreeID user tokens are NOT accepted on user routes. Only S2S service tokens use DiddiFreeID (JWKS).
- **S2S scope names disagree with DiddiGo.** This repo requires `diddimap:traces:write`; DiddiGo asks for `diddimap:map-traces:*`. See `INTEGRATIONS.md` section 5 before touching either side.
- **Two S2S modes on the DiddiGo routes.** If `IDENTITY_JWKS_URL` is set, an RS256 service token is checked first. If that fails (or JWKS is not set), the legacy path compares `X-Client-ID` with `DIDDIGO_SERVICE_CLIENT_ID` and the SHA-256 of the bearer with `DIDDIGO_SERVICE_TOKEN_SHA256`. The legacy path does not check scopes. A 403 from the JWKS path is returned only if the legacy path also fails.
- **New `PyJWKClient` per request** in `decode_identity_service_token`: the key cache is not reused between calls (one JWKS fetch per S2S request).
- **Insecure defaults.** `auth_secret_key` has a dev default in settings and in `docker-compose.portainer.yaml`; `osrm_base_url` defaults to an external host. Both must be overridden by env at deploy. `docker-compose.yaml` holds dev-only DB and pgAdmin passwords.
- **`/health` is static.** It always answers `routing_engine: "available"` without calling OSRM. `/db-health` does run `SELECT 1`.
- **One OSRM profile.** `car`, `motorcycle`, `truck` are business profiles; all use OSRM `driving` (`OSRM_PROFILE`). The `profile` argument of `calculate_route` is not sent to OSRM. `allowed_profile` in settings is not referenced anywhere else in `backend/app/`.
- **Mixed error shapes.** Domain and integration errors return `{status, code, message}`. Plain `HTTPException`s (user auth 401/403, many 404/409/422) return `{"detail": ...}`.
- **Legacy aliases.** Every `/map-traces/...` user route also exists as `/journeys/...` (hidden from OpenAPI). Code and tables still say "journey"; the public word is "map-trace".
- **`GET /places` needs `limit`** (1 to 100); without it the call is rejected. Use `/places/search` or `/geocoding/autocomplete` for UI.
- **Pinning.** `requirements.txt` is unpinned and differs slightly from `pyproject.toml` (no `pydantic` line, no versions). `docker-compose.yaml` uses the OSRM image without a tag; the Portainer file pins `v26.7.3-debian`.
- **Portainer file mounts OSRM data twice** (`/data/osrm1` from `OSRM_DATA_PATH`, `/data/osrm` hard-coded); the `osrm` service ignores `OSRM_DATA_PATH`. Default backend host port there is 8001, not 8000 as `README.md` says.
- **Docs drift.** `README.md` paths point to `E:\AI DIDDI`. Root docs are in French and describe phases; check code first.
- `.gitignore` ends with the line `venv/staging` (looks like two entries merged).

## 10. Graph
`graphify-out/GRAPH_REPORT.md` = overview. Ask the graph instead of re-reading files:
`graphify query "<question>"`, `graphify explain "<Symbol>"`, `graphify path "A" "B"`.
The graph was built from commit `02354741`. God nodes: `User`, `JourneyService`, `Journey`, `MapTraceInsight`, `JourneyDetail`, `JourneyPosition`, `SQLAlchemyJourneyRepository`, `RouteReport`, `JourneyAnalysis`, `Coordinate`.

**Addresses (ticket 386).** Table `addresses` (migration `20261210_0015`, GiST `ix_addresses_location_gist`, unique `osm_type+osm_id`). Filled by `python -m scripts.import_osm_addresses <pbf> [--dry-run] [--bbox]` from OSM nodes with `addr:housenumber` + `addr:street` (ways and relations not read). Re-runnable: known points are skipped, never updated. Source on staging: 83,624 of 83,933 Abidjan points are tagged `MCLU/PADA` (2021-2022). Licence conditions of that source: not verified.

**Heatmap (ticket 368).** Producers (DiddiGo, DiddiSend, DiddiFood) `XADD` batches `geo.activity.batch_reported` v1 (H3 res 9 counts, no lat/lng, no ids) to `<producer>.geoactivity.v1` on the shared `redis-cache`. `python -m app.worker.heatmap` reads them with one consumer group per producer (`diddimap-<producer>-v1`, account `diddimap`, `DIDDI_MAP_GEOACTIVITY_REDIS_URL`): `GeoActivityConsumer` (inbox dedupe on `event_id`, batch and inbox row in one transaction) → `IngestBatch` → `geo_activity_raw` (unique producer+subtype+cell+window: first value wins). Bad batch (schema, resolution != 9, window not aligned, more than 5 min ahead or 1 h old, wrong producer or schema version) or malformed envelope: copied at once to `diddimap.<producer>-dead-letter.v1` and acknowledged (a deviation from "after 5 attempts": retrying a bad contract is useless). A bad item (invalid cell, wrong kind/metric pair, count out of range, demand 0) is dropped and counted, the batch is kept. A failure while handling (database down) leaves the entry pending: `XAUTOCLAIM` retries it, and after 5 deliveries it is dead-lettered. `redis-cache` may evict a stream with its groups: groups are created with `MKSTREAM` and recreated on `NOGROUP` (`geo_activity.stream_lost`). A maintenance loop (every 10 min, `GEOACTIVITY_MAINTENANCE_SECONDS`) rolls the last 3 hours (or everything missed since the worker stopped, at most 14 days) into `geo_activity_hourly` and purges raw 14 days, hourly 1 year, inbox 14 days. `GET /api/v1/heatmap` (admin token or S2S scope `diddimap:heatmap:read`) answers `{cell, demand, supply, bucket_start}`: demand = sum over the range, supply = average over the windows where the cell had supply (summed over subtypes); resolutions 7, 8, 9; ranges older than 14 days read the hourly roll-up (res 7/8, bucket 1h, no zone filter). `GET /api/v1/health/ready` pings the shared Redis (503 when down; `redis: not_configured` when the variable is empty); `/health` stays static. Liveness of the worker: heartbeat file checked by `python -m app.worker.heatmap --check`. Test tool: `python -m scripts.fake_geo_producer`. **Zone pressure (ticket 369):** `GET /api/v1/zones/{id}/pressure` and `POST /api/v1/pressure/lookup` (`zone_ids` or `points`, max 100; `no_go` zones are skipped for points), `heatmap/presentation/pressure_api.py` (mounted by `api.py`) → `ComputePressure` (`application/use_cases/compute_pressure.py`; definitions in its docstring). The window ends at the last full minute; demand = requests in the window, supply = the newest gauge in it, ratio null + `supply_zero` when supply is 0, smoothed ratio = mean of the last 5 one-minute steps, baseline = same hour of the week over 4 weeks from the hourly roll-up (res-8 cells weighted by the share of children inside the zone; null without history), `stale` when the newest window ended more than 180 s ago (setting `PRESSURE_STALE_SECONDS`, default 180, allowed 30 to 3600), `Cache-Control: max-age=30`, scope `diddimap:pressure:read` or admin. Never a price or multiplier. The `confidence` thresholds (low below half the window in samples or demand+supply < 5; high with every window present and demand >= 20) are first values, to tune with real data. Traps: raw rows have no partitioning (about 14 days of rows in one table); the bbox filter is applied after the SQL aggregation (cell centres); every producer stream may hold one invalid `smoketest` entry from the Redis smoke test, which goes to the dead-letter stream.
