# Integrations — abidjanmaps-backend

> Outside view: how this module talks to the other DiddiFree modules.
> Everything in "Exposes" is a **contract**. Changing it follows the contract-change rule in `coord/PROTOCOL.md`.
> Last checked against code: 2026-12-09 (staging after tickets 326, 335, 184). Mark anything unsure as "not verified".

Consumers were checked by reading sibling folders under `D:\DIDDI-DEV` (read-only). The React map front (`abidjanmaps-frontend`) is not cloned there, so it is "not verified".
All paths below are under the prefix `/api/v1` (`backend/app/main.py`).

## 1. Exposes (others depend on this)

### HTTP / WebSocket APIs
| Endpoint or group | Auth (user JWT / S2S / none) | Known consumers | Defined in (file) |
|---|---|---|---|
| `GET /health`, `GET /db-health` | none | `diddi-admin` (`backend/app/modules/integrations/adapters.py`, `/api/v1/health`; probe in `backend/app/modules/health/router.py`); `diddi-observe` lists `diddimap` as "inventoried", metrics and OTLP disabled (`registry/services.json`) | `backend/app/shared/presentation/health_api.py`, `db_health_api.py` |
| `GET /heatmap` (ticket 368) | admin token or S2S scope `diddimap:heatmap:read` | none yet; planned: `diddi-admin` (backoffice) | `backend/app/modules/heatmap/presentation/api.py` |
| `GET /zones/{id}/pressure`, `POST /pressure/lookup` (ticket 369) | S2S scope `diddimap:pressure:read` or admin token | none yet; planned: `diddi-go-backend`, `diddi-send`, `diddifood-backend` (their own surge rules), `diddi-admin` | `backend/app/modules/heatmap/presentation/pressure_api.py` |
| `GET /health/ready` | none | none yet (Redis readiness, 503 when the shared Redis is down) | `backend/app/modules/heatmap/presentation/api.py` |
| `GET /errors/catalog` | none | not verified | `backend/app/shared/presentation/error_catalog_api.py` |
| `POST /route` (route + price estimate; with `traffic=true` also `traffic_duration_s`, `traffic_status` and `traffic_free_flow_duration_s` (Google time without traffic, same route and same call) and `traffic_delay_ratio` = traffic_duration_s / traffic_free_flow_duration_s (Google vs Google), null unless `ok` and the free-flow time is known (ticket 484; never divided by the OSRM duration, which is about 35% optimistic); `traffic_source` ("google") and `traffic_measured_at` (UTC time of the call to Google, not of the cache read: it stays the same during the 300 s cache and moves after it; null unless `ok`); `traffic_reason` when `traffic_status` is `unavailable` (`quota` = Google answered 429, `timeout`, `auth`, `server_error`, `network_error`, `bad_request`, `invalid_response`, `unsupported_profile`; null otherwise; a refusal is kept 30 s in the cache, reason included); traffic values are cached 300 s per start/end cell; always `toll_present` and `toll_amount_xof`: flat `TOLL_AMOUNT_XOF` (default 500) once when a validated toll road is on the OSRM route, 0 when none, null when unknown (lookup failed or Google geometry); not added to `price`; staging has 62 toll road segments: Boulevard HKB, Autoroute du Nord, 4e pont, plus one demo road) | none, except `traffic=true`: service token with scope `diddimap:routing:read` + `X-Client-ID` when `TRAFFIC_TOKEN_MODE=enforce` (default `log`: only warns), ticket 380 | `diddi-go-backend` (`app_base/modules/ride/infra/routing_client.py`, `estimate`); `diddi-send` (`app/modules/delivery/infra/diddimap_http_client.py`, `quote_route`) | `backend/app/modules/routing/presentation/route_api.py` |
| `POST /routes/proposals`, `POST /routes/proposals/detail` | none | `abidjanmaps-frontend` — not verified. `diddi-admin` has a `route_proposals` adapter method that uses GET (see Open questions) | `backend/app/modules/routing/presentation/proposal_api.py` |
| `GET /geocoding/search`, `GET /geocoding/autocomplete` | none | `diddi-go-backend` (`routing_client.py`, `geocode` → `/geocoding/search`; it serves DiddiGo `GET /v1/places/search`, used by `diddifree-frontend` for Go, Send and Food address search); `diddi-admin` (both, adapter + health probe) | `backend/app/modules/map_data/presentation/geocoding_api.py` |
| `GET /geocoding/reverse?lat&lng&radius_m&limit` (tickets 385, 386: `address` object with `precision`, `house_number`) | none | none yet (new) | `backend/app/modules/map_data/presentation/reverse_geocoding_api.py` |
| `GET /places`, `/places/search`, `/places/{id}`, `/places/{id}/history` | none | `diddi-admin` (adapter `collection`, `search`, `detail`, `history`) | `backend/app/modules/map_data/presentation/places_api.py` |
| `GET /roads`, `/roads/search`, `/roads/taxonomy`, `/roads/{id}`, `/roads/{id}/history` | none | `diddi-admin` (same adapter) | `backend/app/modules/map_data/presentation/roads_api.py` |
| `GET /route-reports`, `/route-reports/taxonomy`, `/route-reports/{id}`, `/route-reports/{id}/history` | none | `diddi-admin` (same adapter) | `backend/app/modules/local_enrichment/presentation/api.py` |
| `POST`/`PATCH` on `/roads`, `/places`, `/route-reports` | local user JWT | not verified (`abidjanmaps-frontend` not cloned) | same three files |
| `POST /{roads,places,route-reports}/{id}/validate`, `/reject` | local user JWT, role `admin` | `diddi-admin` (adapter `moderate`; token problem, see Open questions) | same three files |
| `POST /auth/login`, `GET /users/me`, `POST /users`, `GET /users` | none / local user JWT / admin | repo scripts (`backend/scripts/check_phase3_map_traces.py`, `validate_staging.py`); other consumers not verified | `backend/app/modules/users/presentation/api.py` |
| `/map-traces/*` (start, positions, finish, get, analyze, analysis, list) and hidden aliases `/journeys/*` | local user JWT | `diddi-go-backend` only in its fallback mode with `DIDDIMAP_ACCESS_TOKEN` (no S2S config); `abidjanmaps-frontend` not verified | `backend/app/modules/journeys/presentation/api.py` |
| `POST /integrations/diddigo/map-traces/start`, `/{trace_id}/positions`, `/{trace_id}/finish`, `/{trace_id}/analyze` | S2S: bearer service token + `X-Client-ID`, service `diddigo`, scope `diddimap:traces:write` (or legacy static token) | `diddi-go-backend` (`routing_client.py`: `start_trace`, `append_trace_positions`, `finish_trace`, `analyze_trace`) | same file; auth in `backend/app/modules/integrations/presentation/auth.py` |
| `GET /map-trace-insights`, `/review-queue`, `/route-report-candidates`, `/{id}`, `/{id}/detail`; `POST /{id}/validate`, `/reject`, `/convert-to-route-report` | local user JWT, role `admin` | `diddi-admin` (`backend/app/modules/diddimap.py`, adapter `insights`, `insight_detail`, `insight_action`; token problem, see Open questions) | `backend/app/modules/journeys/presentation/api.py` |

Contract source of truth: the code. FastAPI serves `/openapi.json` and `/docs` at runtime; no contract file is stored in the repo. Human-readable notes: `FRONTEND_BRIEFING.md`, `FRONTEND_PHASE3_BRIEF.md`, `DIDDIMAP_ERROR_CATALOG.md`. Error codes: `backend/app/shared/presentation/error_catalog.py`.

Key shapes other modules read (from `backend/app/modules/routing/presentation/schemas.py` and `journeys/presentation/schemas.py`):
- `POST /route` request: `start{lat,lng}`, `end{lat,lng}`, `profile` (`car` | `motorcycle` | `truck`, French aliases accepted), optional `vehicle_width_m`, `vehicle_weight_t`. Response: `status: "ok"`, `route{geometry{type,coordinates}, distance_m, duration_s}`, `price{amount, currency: "XOF"}`.
- DiddiGo trace start: the user start body plus required `source_ride_id` (1 to 80 chars). Response has `id` (DiddiGo stores it as its trace id).
- Positions batch: `positions[]` of `{lat, lng, accuracy_m?, speed_mps?, recorded_at?}`, 1 to 500 items.
- Trace conflict codes DiddiGo relies on: `trace_already_finished`, `trace_not_accepting_positions` (409), `trace_not_found` (404).
- Analysis response fields DiddiGo parses: `actual_distance_m`, `recommendation`, `quality_label`, `quality_score`, `points_count`, `usable_points_count`.

### Events published
| Stream / topic | Event name | Payload defined in | Known consumers |
|---|---|---|---|
| `diddigo.geoactivity.v1`, `diddisend.geoactivity.v1`, `diddifood.geoactivity.v1` on `redis-cache` | `geo.activity.batch_reported` v1 (H3 res 9 counts) | `diddi-go-backend` (372), `diddi-send` (373, started), `diddifood-backend` (374) | `backend/app/modules/heatmap/infrastructure/events/consumer.py`, worker `backend/app/worker/heatmap.py` |

DiddiMap has no Redis, no stream, no outbox and no webhook sender (no such code in `backend/app/`).

### Other (tokens, JWKS, shared files, packages)
| What | Known consumers | Defined in |
|---|---|---|
| S2S audience `diddimap` and required scope `diddimap:traces:write`, expected service name `diddigo` | `diddi-go-backend`; DiddiFreeID must register them (not verified) | `backend/app/modules/integrations/presentation/auth.py`, `backend/app/shared/configuration/settings.py` |
| Legacy DiddiGo static service token (client id + SHA-256 hash of the token) | `diddi-go-backend` (`DIDDIMAP_SERVICE_TOKEN` on its side) | same file; generator `backend/scripts/generate_service_token.py` |
| Local user JWT (HS256, claims `sub`, `role`, `exp`) | this repo; `diddi-go-backend` fallback `DIDDIMAP_ACCESS_TOKEN`; not a DiddiFreeID token | `backend/app/modules/users/infrastructure/security/jwt_token_service.py` |
| Response headers `X-Request-ID`, `X-Response-Time-Ms`. The request id is read from `X-Request-ID` (must match `[A-Za-z0-9._-]{1,128}`, else replaced), then `X-Correlation-ID` only if `X-Request-ID` is absent, else generated. W3C `traceparent` is read. Every response carries `X-Request-ID`, including 500s. Outgoing calls (OSRM, JWKS fetch) send `X-Request-ID`. Logs are JSON lines. (ticket 184, deployed on staging 2026-12-09: headers checked live, JSON logs seen in the container; the `http.route` in the access line misses the `/api/v1` prefix, PM ticket 342) | `diddi-go-backend` sends `X-Request-ID` (same header, HTTP headers are case-insensitive) | `backend/app/main.py` |
| CORS origin allow-list (localhost, private IP ranges, `diddifree.com`, `www.diddifree.com`, `*.vercel.app`, one fixed IP) | browser clients | `backend/app/main.py` |

DiddiMap publishes no JWKS and no shared package.

## 2. Consumes (this module depends on others)

### Calls to other modules
| Module (repo) | What is called | Why | Client code (file) | Config / env var | If it is down |
|---|---|---|---|---|---|
| DiddiFreeID (`diddifree-auth`) | JWKS endpoint (URL fully given by env) | Verify RS256 service tokens on the DiddiGo trace routes | `backend/app/modules/integrations/presentation/auth.py` (`decode_identity_service_token`) | `IDENTITY_JWKS_URL`, `IDENTITY_ISSUER`, `DIDDIMAP_SERVICE_AUDIENCE` | The token is treated as invalid; the legacy static token is tried; else `401 authentication_required`. Public routes are not affected. |

That is the only call to another DiddiFree module. DiddiMap never calls DiddiGo, DiddiPay, DiddiFiles, Rewards, Comms, Support, Send or Food.

### Events consumed
| Stream / topic | Event | From (repo) | Handler (file) |
|---|---|---|---|
| none | — | — | — |

### External services (not DiddiFree)
| Service | Used for | Config / env var |
|---|---|---|
| OSRM (`osrm-routed`, own container in the same compose stack) | `GET /route/v1/{profile}/{lng},{lat};{lng},{lat}` for routes and alternatives — `backend/app/modules/routing/infrastructure/osrm/engine.py` | `OSRM_BASE_URL`, `OSRM_PROFILE`, `OSRM_TIMEOUT_SECONDS`, optional basic auth `OSRM_USERNAME`, `OSRM_PASSWORD`; data path `OSRM_DATA_PATH` (compose) |
| PostgreSQL + PostGIS (own container) | All map data, users, traces | `DATABASE_URL`; compose: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PORT` |
| OpenStreetMap extract (`ivory-coast-latest.osm.pbf` file) | One-off base import — `backend/scripts/import_osm_base.py` | `OSM_IMPORT_BBOX` (other script variables not verified) |
| pgAdmin (compose profile `tools`) | Local DB admin only | set in `docker-compose.yaml` |

OSRM failure mapping: timeout → `504 routing_timeout`; network error, 401/403 or 5xx from OSRM → `503 routing_engine_unavailable`; other 4xx or no route → `404 no_route_found`; bad JSON → `502 invalid_routing_response`.

No OpenTelemetry, no Prometheus `/metrics`, no Loki client in this repo. Logs go to the console through a `logging.StreamHandler` (`backend/app/shared/infrastructure/logging.py`).

## 3. Auth between modules
**How DiddiMap proves who it is.** It does not. It makes no authenticated call to another module and holds no service credentials of its own.

**How DiddiMap checks callers.**
- Public routes (routing, geocoding, searches, reads, taxonomies, health): no check at all.
- User routes: `Authorization: Bearer <token>`, local HS256 token signed with `AUTH_SECRET_KEY` (`AUTH_ALGORITHM`, lifetime `AUTH_TOKEN_EXPIRE_MINUTES`). The user is loaded from the local `users` table and must be active. Admin routes need `role == "admin"` (`backend/app/modules/users/presentation/dependencies.py`).
- Map-trace insight admin routes (`/map-trace-insights/*`: lists, review queue, route-report candidates, detail, validate, reject, convert) also accept a **DiddiFreeID user token** (ticket 335, merged and deployed on staging; `require_admin_or_identity_admin`). Needs `IDENTITY_JWKS_URL`. Checks: RS256 signature by JWKS, issuer `IDENTITY_ISSUER`, claims `exp, iat, sub, iss, role`, `role == "admin"`, `status == "active"`, not a service token. No `aud` check (DiddiFreeID user tokens have none). Such a reviewer has no local user row: `reviewed_by` stays empty and the review note starts with `[reviewer: <sub>@identity.diddifree]`; a converted route report gets that value in `reported_by`. Other admin routes (`/places`, `/roads`, `/route-reports`, `/users`) still accept only the local token.
- DiddiGo S2S routes (`/integrations/diddigo/...`): bearer service token + header `X-Client-ID` (`require_diddigo_service_client`).
  1. If `IDENTITY_JWKS_URL` is set: RS256 signature, issuer `IDENTITY_ISSUER` (default `diddifree-id`), audience `DIDDIMAP_SERVICE_AUDIENCE` (default `diddimap`), required claims `exp, iat, sub, iss, aud, scope, token_type`, `role` and `token_type` = `service`, `status` = `active`, `client_id` claim equals `X-Client-ID`, service name `diddigo` (from `service_name`, `service`, or `sub` = `service:diddigo`), scope contains `diddimap:traces:write`.
  2. Else, or if step 1 fails: legacy check — `X-Client-ID` equals `DIDDIGO_SERVICE_CLIENT_ID` and SHA-256 of the bearer equals `DIDDIGO_SERVICE_TOKEN_SHA256`. No scope check on this path.
- Trace ownership: a service only reaches traces with `source_service = "diddigo"` and its own `source_client_id`.
- A generic `require_service_client(required_scope, expected_service_name)` dependency exists in the same file but no route uses it yet.

## 4. If you change X, tell Y
| If you change... | These repos must know | How they are affected |
|---|---|---|
| `POST /api/v1/route` path, request fields or response fields (`status`, `route.distance_m`, `route.duration_s`, `price`) | `diddi-go-backend`, `diddi-send` | Ride quotes and delivery quotes fail or use wrong distance/duration. |
| Making `/route` or `/geocoding/*` require auth | `diddi-go-backend`, `diddi-send`, `diddi-admin` | They already send a token when configured, but scopes differ (see Open questions); calls may get 401/403. |
| `GET /geocoding/search` or `/geocoding/autocomplete` params or result shape | `diddi-go-backend` (and through it `diddifree-frontend`), `diddi-admin` | Address search in the app; admin search and health probes. |
| `/integrations/diddigo/map-traces/*` paths, bodies, response `id`, analysis fields, trace error codes | `diddi-go-backend` | Trace collection and trace-based analysis of rides. |
| Scope name `diddimap:traces:write`, audience `diddimap`, issuer, expected service name, `X-Client-ID` rule | `diddi-go-backend`, `diddifree-auth` (client registration) | S2S calls get 401/403. |
| Removing the legacy static token path (`DIDDIGO_SERVICE_CLIENT_ID`, `DIDDIGO_SERVICE_TOKEN_SHA256`) | `diddi-go-backend`, whoever runs the Portainer stacks | DiddiGo deployments still on `DIDDIMAP_SERVICE_TOKEN` lose trace access. |
| Local user JWT format or `/auth/login` | `diddi-go-backend` (fallback `DIDDIMAP_ACCESS_TOKEN`), `diddi-admin` (if it gets a DiddiMap token one day), `abidjanmaps-frontend` (not verified) | User-token calls fail. |
| `/roads`, `/places`, `/route-reports`, `/map-trace-insights` read or moderation routes | `diddi-admin` | DiddiMap screens and moderation in the backoffice. |
| Error body shape or error codes | `diddi-go-backend` (reads `code` on trace conflicts), other HTTP consumers (not verified) | Error handling keyed on `code`. |
| `/api/v1/health` path or body | `diddi-admin`, `diddi-observe`, compose healthchecks in this repo | Probes and container health. |
| Coverage box or fare settings (`COVERAGE_*`, `BASE_FARE_XOF`, `PRICE_PER_KM_XOF`, ...) | `diddi-go-backend`, `diddi-send` (whether they use the returned `price` is not verified) | More `409 out_of_coverage`; different price estimate. |
| `docker-compose.portainer.yaml` env var names, staging host name | whoever runs the Portainer stack (human); `diddi-admin`, `diddi-send` have the staging URL as default or example | Variables silently ignored; consumers point to a dead URL. |

## 5. Open questions
- **Scope mismatch with DiddiGo (three repos, two naming sets).** DiddiGo requests tokens with scopes `diddimap:map-traces:write` (start, positions, finish) and `diddimap:map-traces:analyze` (analyze), one scope per token (`diddi-go-backend/app_base/modules/ride/infra/routing_client.py`, and its `INTEGRATIONS.md`). DiddiMap requires `diddimap:traces:write` on all four routes. `diddifree-auth/INTEGRATIONS.md` says its script `scripts/provision_diddimap_clients.py` grants DiddiGo `diddimap:routing:read`, `diddimap:geocoding:read`, `diddimap:traces:write` — the DiddiMap names (script itself not read here). So DiddiMap and DiddiFreeID agree; DiddiGo is the odd one. Expected result with S2S client credentials: the token request for a `map-traces` scope is refused by DiddiFreeID, or DiddiMap answers `403 service_scope_invalid`. Traces only work if the legacy static token is still configured, or if the live client record was edited.
  **Live state on staging (tester campaign 001, 2026-11-24, ticket 012):** no 403. The four S2S routes answer `start` 201, `positions` 201, `finish` 200, `analyze` 200. DiddiGo staging has no DiddiMap client secret and sends the legacy static token with client id `diddigo-staging`, so the legacy path (SHA-256 check, no scope check) is the live path. The DiddiFreeID path is never used on staging, so the scope mismatch is hidden, not solved. `IDENTITY_JWKS_URL` on staging is `https://auth-staging.diddifree.com/.well-known/jwks.json` and answers 200. `POST /route` and `GET /geocoding/search` work for DiddiGo. Traces sent were a straight line (label `weak`); a realistic road-following trace was not tested. Reported by the tester; not re-run here.
- **Accent-insensitive search (ticket 326, merged and deployed; "lycee" and "lycée" verified live on staging 2026-12-09).** `GET /geocoding/search`, `/geocoding/autocomplete` and place/road searches ignore case and accents. Response shape unchanged, so no contract change. Needs migration `20261209_0013` (extension `unaccent`); the DB user must be allowed to create it (`unaccent` is a trusted extension on PostgreSQL 13+; not verified on the staging DB).
- **Unused scopes.** DiddiGo also requests `diddimap:routes:read` and `diddimap:places:read` for `/route` and `/geocoding/search`; DiddiFreeID provisions `diddimap:routing:read` and `diddimap:geocoding:read`. DiddiMap checks no token on those routes, so the names only matter at token request time on the DiddiGo side (a refused token request would break DiddiGo quotes and place search even though DiddiMap is public — not verified).
- **DiddiAdmin sends a DiddiFreeID token to DiddiMap admin routes (ticket 335).** Fixed for `/map-trace-insights/*`, deployed on staging 2026-12-09: DiddiAdmin calls to `review-queue` and `route-report-candidates` answer 200 in the container logs (the validate/reject/convert commands were not seen). DiddiFreeID's role claim is `admin` (DiddiAdmin's `superadmin`/`moderator` are its own RBAC, not in the token). Not yet covered: other admin routes (`/places`, `/roads`, `/route-reports`, `/users`) if DiddiAdmin calls them with the same token. Staging needs `IDENTITY_JWKS_URL` set (it is) and the image must include `cryptography` (added to `requirements.txt`).
- **DiddiAdmin manifest commands.** `diddi-admin/INTEGRATIONS.md` reports 9 queued manifest commands for `diddimap` with no credential config in its worker. This repo holds no admin manifest file. Which DiddiMap routes they target was not read.
- **DiddiAdmin calls `GET /api/v1/routes/proposals`** (still 405 in the staging logs on 2026-12-09, ticket 338 sent to diddi-admin). Here the route is POST only. Confirmed in ticket 335: DiddiAdmin must use `POST /api/v1/routes/proposals` (body = a route request) or drop the call. Looks dead or wrong on the admin side (`diddi-admin/backend/app/modules/integrations/adapters.py`, `route_proposals`).
- **DiddiGo sends `source_service: "diddigo"` in the trace start body.** DiddiMap's schema has no such field; it takes the service name from the token. The extra field is ignored (default pydantic behaviour; not tested here).
- **DiddiSend** can send an S2S token to `/route` (`DIDDIMAP_SERVICE_*` settings). DiddiMap ignores it. DiddiSend also accepts alternative response keys (`data`, `result`, `distance`), which DiddiMap never sends.
- **`diddifree-frontend`** has no direct call to DiddiMap in `app/lib`, `app_plus/lib` or `packages` (it goes through DiddiGo `GET /v1/places/search`). Its `INTEGRATIONS.md` agrees and adds that the apps draw routes with a public OSRM server by default, so the drawn route can differ from the DiddiMap route used for the quote. **`diddifood-backend`** (its file agrees) and **`diddi-review-worker`**: no call found.
- **`abidjanmaps-frontend`** (React) is not cloned; its use of proposals, contributions and local login is not verified.
- **DiddiObserve**: `diddimap` is only inventoried; this repo exposes no `/metrics` and no OTLP export.
- **Staging URL scheme.** Docs and DiddiAdmin's example use `http://abidjanmaps-backend-staging.diddifree.com`; DiddiSend's default uses `https://`. Tester check 2026-11-24 (ticket 012): both schemes answer 200 on staging. DiddiGo uses `http://`, so its static token travels in clear (PM ticket 010).
- Root docs (`FRONTEND_BRIEFING.md`, `PHASE_STATUS.md`, `DEPLOYMENT.md`, `guide.txt`) were only skimmed; `.env` files were not opened. Env var names come from `backend/app/shared/configuration/settings.py`, `backend/.env.example` (names only) and the compose files.

### How a module should use the zone pressure (ticket 369)
- DiddiMap gives a **neutral signal**, never a price or multiplier. Thresholds, caps, hysteresis and the kill switch are the module's own rules.
- Ask `GET /api/v1/zones/{id}/pressure?service=go|send|food&window_minutes=5` (or `POST /api/v1/pressure/lookup` with `zone_ids` or `points`, up to 100) with a service token of scope `diddimap:pressure:read` and `X-Client-ID`. Answers carry `Cache-Control: max-age=30`: fetch every 30 to 60 seconds and keep the answer in memory; do not call per quote.
- Read `demand`, `supply`, `ratio` (null when `supply_zero` is true: treat as maximum pressure only if your rules say so), `ratio_smoothed` (steadier, prefer it for rules), `vs_baseline` (null until 4 weeks of history), `samples` and `confidence`.
- **No surge when the answer is missing, `stale` is true, or `confidence` is `low`.** Lock the multiplier for the life of a quote.
