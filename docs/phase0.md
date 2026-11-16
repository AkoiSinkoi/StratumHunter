# Phase 0 notes

## Data source reality check

Spansh publishes two relevant dumps:

| File | Contents | Loader mode |
|---|---|---|
| `galaxy.json.gz` | Systems with coordinates, factions, stations and nested `bodies` | `--galaxy` |
| `systems.json.gz` | Brief system list with coordinates, no bodies | `--systems` |

There is no separate public "bodies" dump in the documented download API. The
galaxy dump is the body source.

## `wasFootfalled` is not in Spansh

The Spansh `Body` schema (v3.3.0) does **not** contain `wasDiscovered`,
`wasMapped` or `wasFootfalled`. Those flags come from the player's journal on the
client. The server schema keeps them nullable for future imports, but the Spansh
loader leaves them `NULL`.

Consequences:

* The server cannot truthfully promise "this body is untouched by other players".
* `/candidates` exposes `footfall_status = unknown` for Spansh-only rows; the
  client must not interpret that as "not visited" unless it has its own
  verified journal data.
* The local client journal remains the authoritative source for first-logged
  decisions. This is why the architecture keeps private state local.

## Candidate filter

Bodies are stored only if they match:

* `type = Planet`, `subType = High metal content world`, `isLandable = true`;
* `atmosphereType` is one of `Thin Ammonia`, `Thin Carbon dioxide`,
  `Thin Sulphur dioxide`;
* `0.05 <= gravity <= 0.61`;
* `165 < surfaceTemperature <= 240`;
* `surfacePressure < 0.10`;
* `wasFootfalled` is not `true` (unknown is kept).

A narrow high-confidence band (`165 < T <= 200`, `0.15 <= g <= 0.45`) is exposed
as `tier=high` on `/candidates`. Calibrated on 208 confirmed finds and 940 HMC
controls: precision 95.8% / recall 85.2%, versus 84.6% / 96.8% for the full
predicate.

The same predicate is duplicated in `schema.sql` (partial indexes and
`v_stratum_candidates`) and `spansh.py`. Keep them in sync when calibrating.

## Load modes

* `--fresh` truncates `bodies`, `systems`, `neutron_graph` and uses direct
  `COPY`. Use it for the initial import only, with one input file.
* Without `--fresh`, batches go through temporary staging tables and
  `INSERT ... ON CONFLICT`, so repeated runs do not duplicate rows.
* `--dry-run` parses and counts without a database.

## Performance notes

* The loader streams JSON; it never calls `json.load` on the dump.
* Load `galaxy.json.gz` for both systems and candidate bodies. Loading
  `systems.json.gz` alone gives systems but no bodies.
* A production initial import should run with indexes dropped/created after the
  load. The prototype keeps indexes in place for simplicity and correctness.
* `bodies` is intentionally candidate-only; the full planet catalog would be
  much larger than the planned 6 GB loaded size. The current compressed
  `galaxy.json.gz` is about 119 GB, so the download itself needs separate disk
  planning.

## Phase 0.2 API contract

The FastAPI app is created by `app.main:create_app`. Production wiring uses
`PostgresRepository`; tests inject protocol-compatible fakes.

### On-demand Spansh backend

`STRATUM_GALAXY_BACKEND=spansh` swaps in `SpanshGalaxyRepository`, which answers
the same endpoints from the public Spansh API and needs no local database. The
route layer, models and footfall contract are unchanged; switching back to
PostgreSQL is an environment variable.

Endpoints verified live (the frontend uses them, they are not in the public
OpenAPI document):

| Endpoint | Returns |
|---|---|
| `GET /api/search/systems?q=<name>` | `{"count", "results": [{id64, name, x, y, z}]}` |
| `GET /api/system/{id64}` | `{"record": {... "bodies": [summary]}}` |
| `GET /api/body/{id64}` | `{"record": {... gravity, surface_temperature, surface_pressure, atmosphere}}` |

Behaviour and limits:

* Search is fuzzy and returns a fixed page of ten results; `size`, `offset`,
  `start` and `from` are ignored, so paging past ten returns nothing.
* System records contain only body summaries; gravity/temperature/pressure need
  one `/api/body/{id64}` call per body. The repository fetches only
  `subtype == "High metal content world"` planets, then applies the same
  `is_stratum_candidate` predicate as the loader, so results match the database.
* `was_footfalled` is always `NULL`, hence `footfall_status = unknown`.
* Results are cached in process for `STRATUM_SPANSH_GALAXY_CACHE_TTL_SECONDS`
  (default 300 s).

Live validation: `GET /systems?id64=10477373803` returned Sol, and a scan of 30
bubble systems found one real candidate, Nanomam 3 (gravity 0.432,
216.9 K, 0.0124 atm, thin CO₂). Venus is correctly excluded (`is_landable`).

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET /systems?q=...` or `?id64=...` | no | Name search or exact ID64 |
| `GET /systems/{id64}` | no | Exact system |
| `GET /bodies?system_id64=...` | no | Stored candidate bodies for a system |
| `GET /candidates?system_id64=...` | no | Candidate view with footfall status |
| `GET /candidates?system_ids=1,2,3` | no | Batch candidate lookup (max 100 systems) |
| `POST /route` | no | Submit a Spansh Galaxy Plotter job |
| `GET /route/{job}` | no | Proxy a Spansh route result |
| `POST /auth` | no | Exchange a configured API key for a JWT |
| `POST /push/inara` | JWT `push:inara` | Batch Inara event push |
| `GET /health` | no | Liveness/version |

### Footfall contract

`was_footfalled` remains nullable. The API maps it as follows:

| DB value | `footfall_status` | Meaning |
|---|---|---|
| `NULL` | `unknown` | No journal proof either way |
| `false` | `untouched` | Explicitly reported as not footfalled |
| `true` | `visited` | Explicitly reported as footfalled |

`footfall` query values are `any`, `untouched`, `visited`. `any` includes
unknown rows.

### Spansh route endpoint

The Spansh public OpenAPI document covers `/system`, `/body`, `/station` and
`/dump`, not the plotters. There are two relevant form endpoints:

* `POST /api/route` (classic): `from`, `to`, `range`, `efficiency`, optional
  `via`, `supercharge_multiplier`;
* `POST /api/generic/route` (exact): `source`, `destination`, ship fuel/mass
  parameters, `algorithm`, `max_time`, `cargo` and boost flags.

Both contracts were verified against the JavaScript served by `spansh.co.uk`;
live validation requests confirmed that classic requires `from`, `to`, `range`
and exact requires ship details. `/route` accepts `mode=classic` (default) or
`mode=exact`, validates the corresponding fields, forwards the form, and
returns the queued `job` identifier. Results are fetched from
`GET /api/results/{job}`.

The exact mode deliberately requires the caller to supply fuel/mass values;
the server does not fetch or parse a ship build yet.

### Auth and Inara

`POST /auth` accepts a static key from `STRATUM_API_KEYS` and returns a
short-lived HS256 JWT with scope `push:inara`. `/push/inara` accepts up to 500
events, splits them into batches (default 100) and forwards them to Inara API
v1. Credentials are per request by default; a single-user deployment may use
the `STRATUM_INARA_*` fallback variables. Phase 0.2 does not persist Inara
keys.

The live Inara and EDSM hosts may return 503/403 to non-browser egress even
when a browser session works; integration verification is deferred to the
deployment machine with the required network access.

## Deployment checklist

`docs/deploy.md` contains the ordered procedure: install, create the database,
apply the schema, download and load the Spansh dump, start the service, run the
gate and perform the live Spansh/Inara checks.

The gate itself is automated by `server/scripts/phase0_gate.py`. It reads the
candidate count from `v_stratum_candidates`, measures p95 latency for the main
read endpoints and exits non-zero when either the 100-candidate minimum or the
100 ms p95 limit is not met. Results from the deployment machine should be
recorded here.
