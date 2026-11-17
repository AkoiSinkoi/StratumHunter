# Stratum Hunter

Analytics and route-planning tool for finding and logging **Stratum Tectonicas**
in Elite Dangerous: Odyssey. The project is split into a public galaxy server
and a private local client.

This repository currently contains **phase 0.2**:

- PostgreSQL schema for systems, candidate bodies, neutron graph, users/API
  keys and ingestion runs;
- a streaming loader for the Spansh `galaxy.json.gz` and `systems.json.gz`
  dumps;
- FastAPI endpoints for system/body/candidate lookup, Spansh route proxy,
  API-key to JWT exchange and authenticated Inara batch push;
- a pluggable galaxy backend: PostgreSQL for the full dump, or on-demand Spansh
  lookups for a single system without any local database;
- unit tests for parsing, candidate filtering, API contracts and HTTP clients.

Phases 1 (EV planner), 2 (journal feedback loop), 3 (overlay), 4 (deployment),
5 (calibration) and 6 (target route) are not implemented yet.

## Layout

```text
StratumHunter/                  repository root
├── server/
│   ├── app/
│   │   ├── api/
│   │   │   ├── deps.py
│   │   │   └── routes/          # galaxy, route, auth, push
│   │   ├── db/
│   │   │   ├── repository.py    # async psycopg repository
│   │   │   ├── spansh_repository.py  # on-demand Spansh backend
│   │   │   ├── schema.sql
│   │   │   └── loaders/spansh.py
│   │   ├── models/              # Pydantic request/response models
│   │   ├── pretraining/         # propose / ingest / fit loop
│   │   ├── services/            # Spansh, Inara, JWT clients
│   │   ├── config.py
│   │   └── main.py
│   ├── tests/
│   ├── scripts/
│   │   └── phase0_gate.py       # latency/candidate acceptance check
│   ├── .env.example
│   ├── pyproject.toml
│   └── requirements.txt
├── client/                      # placeholder for phase 2-3
├── shared/                      # placeholder for shared models/constants
├── docs/
│   ├── deploy.md
│   ├── phase0.md
│   ├── pretraining.md
│   └── pretraining_batch_01.md
└── README.md
```

## Quick start

Requirements: Python 3.11+, PostgreSQL 15+.

```bash
cd server
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Create the database and apply the schema:

```bash
createdb stratum_hunter
psql "postgresql://localhost/stratum_hunter" -f app/db/schema.sql
```

Download the Spansh dumps separately (the loader does not download them):

- `https://downloads.spansh.co.uk/galaxy.json.gz` — systems + bodies;
- `https://downloads.spansh.co.uk/systems.json.gz` — brief systems.

The current `galaxy.json.gz` is about **119 GB** compressed; plan disk space
before downloading it. The `systems.json.gz` file is about **6.4 GB**.

Initial load with fast `COPY`:

```bash
python -m app.db.loaders.spansh \
  --dsn "postgresql://localhost/stratum_hunter" \
  --galaxy data/galaxy.json.gz \
  --fresh \
  --batch-size 5000
```

A smoke test without a database:

```bash
python -m app.db.loaders.spansh \
  --galaxy tests/fixtures/galaxy.sample.json \
  --dry-run \
  --limit 10
```

Re-running without `--fresh` uses staging tables plus `ON CONFLICT`, so it is
idempotent:

```bash
python -m app.db.loaders.spansh \
  --dsn "postgresql://localhost/stratum_hunter" \
  --galaxy data/galaxy.json.gz
```

## Run the API

```bash
cd server
export STRATUM_DATABASE_URL="postgresql://localhost/stratum_hunter"
export STRATUM_JWT_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export STRATUM_API_KEYS="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell use `$env:STRATUM_... = "..."` instead of `export`.

### Without PostgreSQL: on-demand Spansh mode

The service can answer single-system questions straight from the public Spansh
API, without a local database:

```bash
cd server
export STRATUM_GALAXY_BACKEND=spansh
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`/systems`, `/bodies` and `/candidates` then resolve the requested system on
demand. The repository protocol and the response models are identical, so
switching back is just `STRATUM_GALAXY_BACKEND=postgres` plus a loaded database.

Live example (verified): `GET /systems?id64=10477373803` returns Sol with its
main star, and `GET /candidates?system_id64=4752121268587` returns Nanomam 3
(`g=0.43`, `216.9 K`, `0.0124 atm`, thin CO₂).

Differences from the database mode:

* `/systems?q=` uses the Spansh fuzzy search, not a substring match, and returns
  at most ten results; `offset` beyond that is empty.
* `bodies` in PostgreSQL stores only Stratum candidates, so `/bodies` and
  `/candidates` return candidate bodies only — the same rows as the database.
* Spansh exposes no journal flags, so `footfall_status` is always `unknown` and
  `footfall=untouched|visited` returns nothing.
* Every system costs one HTTP request plus one per high-metal-content planet;
  results are cached for `STRATUM_SPANSH_GALAXY_CACHE_TTL_SECONDS` (default
  300 s). This mode is for checking a named system, not for galaxy-wide scans.

The galaxy endpoints are read-only and unauthenticated:

```bash
curl "http://127.0.0.1:8000/systems?id64=10477373803"
curl "http://127.0.0.1:8000/systems?q=Sol"
curl "http://127.0.0.1:8000/bodies?system_id64=10477373803"
curl "http://127.0.0.1:8000/candidates?system_ids=10477373803,10477373804"
curl "http://127.0.0.1:8000/candidates?system_id64=10477373803&footfall=untouched"
```

`/candidates` uses a three-state footfall contract:

- `unknown` — Spansh has no journal flag; this is **not** proof of no visits;
- `untouched` — a journal/client source explicitly says `WasFootfalled=false`;
- `visited` — a journal/client source explicitly says `WasFootfalled=true`.

The filter values are `any` (default), `untouched` and `visited`.

Route proxy (classic mode, default):

```bash
curl -X POST "http://127.0.0.1:8000/route" \
  -H "Content-Type: application/json" \
  -d '{"source":10477373803,"destination":10477373804,"range":60,"efficiency":60}'

curl "http://127.0.0.1:8000/route/<job-id>"
```

Classic mode forwards a range/efficiency request to Spansh `/api/route`.
Exact mode forwards ship fuel/mass parameters to `/api/generic/route`:

```bash
curl -X POST "http://127.0.0.1:8000/route" \
  -H "Content-Type: application/json" \
  -d '{
    "mode": "exact",
    "source": 10477373803,
    "destination": 10477373804,
    "fuel_power": 18,
    "fuel_multiplier": 0.012,
    "optimal_mass": 1050,
    "base_mass": 350,
    "tank_size": 32,
    "internal_tank_size": 1,
    "max_fuel_per_jump": 5
  }'
```

`GET /route/{job_id}` proxies `/api/results/{job_id}`. Both form contracts were
verified against the public Spansh JavaScript client and a live validation
request, not guessed. `/route` is unauthenticated in phase 0.2; put it behind
rate limiting or authentication before exposing the service publicly.

Auth and Inara push:

```bash
TOKEN=$(curl -s -X POST "http://127.0.0.1:8000/auth" \
  -H "Content-Type: application/json" \
  -d '{"api_key":"<STRATUM_API_KEYS>"}' | python -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')

curl -X POST "http://127.0.0.1:8000/push/inara" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "credentials": {
      "api_key": "<Inara API key>",
      "commander_name": "<CMDR name>",
      "commander_frontier_id": "<Frontier ID>"
    },
    "events": [{
      "eventName": "FSDJump",
      "eventTimestamp": "2026-11-16T10:00:00Z",
      "eventData": {"StarSystem": "Sol", "SystemAddress": 10477373803}
    }]
  }'
```

In phase 0.2 Inara credentials are supplied per request and are **not**
persisted server-side. A single-user deployment can set
`STRATUM_INARA_API_KEY`, `STRATUM_INARA_COMMANDER_NAME` and
`STRATUM_INARA_COMMANDER_FRONTIER_ID` as fallback. The schema already has
encrypted per-user columns for phase 2.

## Tests and static checks

```bash
cd server
pytest
ruff check .
mypy app
```

The tests do not require PostgreSQL, Docker, a live Spansh route job or a live
Inara key. They use protocol-based fakes and `httpx.MockTransport`. The current
suite has 65 tests.

## Phase 0 gate status

Local unit tests, linting and type checks pass. The following still require the
deployment machine:

- apply `schema.sql` to a real PostgreSQL instance and run the loader against a
  Spansh dump;
- verify API latency under 100 ms with more than 100 candidate bodies;
- submit a real Spansh route job and push a real Inara batch (the current
  egress receives Inara 503 and EDSM Cloudflare 403 responses).

`docs/deploy.md` is the ordered checklist for that machine. Once the service is
running against the loaded database, the gate itself is automated:

```bash
cd server
python scripts/phase0_gate.py \
  --base-url http://127.0.0.1:8000 \
  --dsn "postgresql://localhost/stratum_hunter" \
  --samples 50
```

The script counts `v_stratum_candidates`, measures p95 latency for the main
read endpoints, prints a table and exits non-zero unless both requirements are
met.

Do not treat phase 0 as complete until those checks pass.

## Important data caveat

Spansh's `galaxy.schema.json` does **not** expose `wasDiscovered`, `wasMapped`
or `wasFootfalled`. Those are journal fields. The schema keeps them nullable and
the loader leaves them `NULL` for Spansh data. The client journal is the
authoritative source for whether a body was actually footfalled.

Therefore, do not read `was_footfalled = NULL` as "untouched". `/candidates`
returns `footfall_status` explicitly so the client can make that distinction.

## Candidate body filter

The loader keeps only bodies matching the static Stratum Tectonicas filter:

- `type = Planet`, `subType = High metal content world`, `isLandable = true`;
- atmosphere: `Thin Ammonia`, `Thin Carbon dioxide` or `Thin Sulphur dioxide`;
- gravity `0.05..0.61 G`;
- surface temperature `> 165 K` and `<= 240 K`;
- surface pressure `< 0.10 atm`;
- `wasFootfalled` is not `true` (unknown is kept).

Inside that set, `/candidates?tier=high` returns the narrow band
`165 < T <= 200 K` with `0.15 <= g <= 0.45`. On the calibration sample
(208 confirmed finds, 940 HMC controls) it had precision 95.8% / recall 85.2%,
versus 84.6% / 96.8% for the full predicate. Every candidate carries a `tier`
field (`high` or `standard`), and `tier=standard` returns the remainder.

The same predicate is in `app/db/schema.sql` (partial indexes and view) and in
`app/db/loaders/spansh.py`. Keep them in sync when the model is recalibrated.

Because `bodies` is candidate-only, `/bodies` returns only the stored candidate
bodies. A full-planet endpoint would need a separate staging table.

## Pre-training loop

The filter above is a hypothesis fitted on already-known finds. The
`server/app/pretraining/` package turns it into a measurable loop: propose a
compact batch of systems more than 3000 ly from Sol, fly them, report the planet
data, refit the windows, repeat.

```bash
cd server
python -m app.pretraining propose --distance-min 3000 --distance-max 3400 \
  --markdown ../docs/pretraining_batch_02.md
python -m app.pretraining ingest --file ../docs/flight_report_01.txt
python -m app.pretraining ingest-journal "<journal directory>"
python -m app.pretraining fit
```

`propose` is the only command that needs network access (Spansh); everything
else works on `server/data/observations.jsonl`, an append-only JSON Lines log
that is last-write-wins per body. `fit` prints the baseline metrics, a
temperature histogram and the best variant from a small grid, each proportion
with a Wilson 95% interval. See [docs/pretraining.md](docs/pretraining.md) for
the report format and the promotion rule.

`docs/pretraining_batch_01.md` is the first generated flight sheet.

## Design decisions

1. **PostgreSQL is the deployment store.** The galaxy tables are read-mostly and
   bulk-loaded; users and encrypted Inara keys need transactions and concurrent
   writes. DuckDB is useful for offline analysis, but not the production target.
2. **`bodies` is candidate-only.** This follows the planned ~6 GB loaded size
   instead of storing every planet. The compressed Spansh galaxy dump itself is
   much larger (~119 GB).
3. **ID64 is `BIGINT`.** It gives fast joins/indexes; current Elite IDs fit into
   signed 64-bit. If a future dump exceeds that, migrate to `NUMERIC(20,0)`.
4. **Streaming parser, no `json.load`.** `galaxy.json.gz` is far too large. The
   loader handles both a top-level JSON array (Spansh's pretty-printed form) and
   JSON Lines.
5. **Two load paths.** `--fresh` uses direct `COPY` for the first import;
   normal runs use staging + `ON CONFLICT` so a retry is safe.
6. **JWT is short-lived and stateless.** Static API keys are exchanged for
   HS256 tokens. Per-user keys and refresh/revocation can replace the static
   list without changing route authorization.
7. **No memory reading.** The project only uses journal files, public APIs and a
   regular overlay window; there are no game-memory injections.
