# Stratum Hunter

Analytics and route-planning tool for finding and logging **Stratum Tectonicas**
in Elite Dangerous: Odyssey. The project is split into a public galaxy server
and a private local client.

This repository currently contains **phase 0.1**:

- PostgreSQL schema for systems, candidate bodies, neutron graph, users/API
  keys and ingestion runs;
- a streaming loader for the Spansh `galaxy.json.gz` and `systems.json.gz`
  dumps;
- unit tests for parsing, candidate filtering and dry-run behaviour.

Phases 0.2 (FastAPI endpoints), 1 (EV planner), 2 (journal feedback loop),
3 (overlay), 4 (deployment), 5 (calibration) and 6 (target route) are not
implemented yet.

## Layout

```text
stratum-hunter/
├── server/
│   ├── app/
│   │   ├── db/
│   │   │   ├── schema.sql
│   │   │   └── loaders/spansh.py
│   │   └── __init__.py
│   ├── tests/
│   ├── pyproject.toml
│   └── requirements.txt
├── client/                 # placeholder for phase 2-3
├── shared/                 # placeholder for shared models/constants
├── docs/phase0.md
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

## Tests and static checks

```bash
cd server
pytest
ruff check .
mypy app
```

The tests do not require PostgreSQL or `psycopg`; they exercise the parser and
candidate predicate with fixtures and compressed files.

## Important data caveat

Spansh's `galaxy.schema.json` does **not** expose `wasDiscovered`, `wasMapped`
or `wasFootfalled`. Those are journal fields. The schema keeps them nullable and
the loader leaves them `NULL` for Spansh data. The client journal is the
authoritative source for whether a body was actually footfalled.

Therefore, do not read `was_footfalled = NULL` as "untouched". The phase 0
candidate API will need to distinguish **known untouched**, **known visited**
and **unknown**; the current schema supports that distinction, but the public
Spansh dump alone cannot populate it.

## Candidate body filter

The loader keeps only bodies matching the static Stratum Tectonicas filter:

- `type = Planet`, `subType = High metal content world`, `isLandable = true`;
- atmosphere: `Thin Ammonia`, `Thin Carbon dioxide` or `Thin Sulphur dioxide`;
- gravity `0.05..0.61 G`;
- surface temperature `> 165 K`;
- surface pressure `< 0.09 atm`;
- `wasFootfalled` is not `true` (unknown is kept).

The same predicate is in `app/db/schema.sql` (partial index and view) and in
`app/db/loaders/spansh.py`. Keep them in sync when the model is recalibrated.

## Design decisions

1. **PostgreSQL is the deployment store.** The galaxy tables are read-mostly and
   bulk-loaded; users and encrypted Inara keys need transactions and concurrent
   writes. DuckDB is useful for offline analysis, but not the production target.
2. **`bodies` is candidate-only.** This follows the planned ~6 GB size instead
   of storing every planet. A future recalibration may require a full-body
   staging table, but that is a deliberate migration.
3. **ID64 is `BIGINT`.** It gives fast joins/indexes; current Elite IDs fit into
   signed 64-bit. If a future dump exceeds that, migrate to `NUMERIC(20,0)`.
4. **Streaming parser, no `json.load`.** `galaxy.json.gz` is far too large. The
   loader handles both a top-level JSON array (Spansh's pretty-printed form) and
   JSON Lines.
5. **Two load paths.** `--fresh` uses direct `COPY` for the first import;
   normal runs use staging + `ON CONFLICT` so a retry is safe.
6. **No memory reading.** The project only uses journal files, public APIs and a
   regular overlay window; there are no game-memory injections.
