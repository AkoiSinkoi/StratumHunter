# Deployment and phase 0 gate

This machine cannot finish phase 0: it has no PostgreSQL, no Docker, and the
Spansh galaxy dump is about 119 GB. The remaining work runs on the deployment
machine, which also needs network access to Inara and EDSM.

Everything below is a single ordered checklist. Do not skip step 4: the loader
and the API share one candidate predicate, and the gate is meaningless on an
empty database.

## 1. Prerequisites

* Python 3.11 or newer.
* PostgreSQL 15 or newer, reachable over TCP.
* Disk space: at least 120 GB for the compressed `galaxy.json.gz` plus room for
  the compressed download and PostgreSQL WAL/temp files.
* Outbound HTTPS to `downloads.spansh.co.uk`, `spansh.co.uk`, `inara.cz`,
  `eddn.edcd.io` and GitHub.

## 2. Install

```bash
git clone https://github.com/AkoiSinkoi/FirstScriptTest.git
cd FirstScriptTest
git checkout TheFirstProjED_NC
python -m venv .venv
.venv/bin/pip install -r stratum-hunter/server/requirements.txt
```

Run all server commands from `stratum-hunter/server` so the `app` package is
importable:

```bash
cd stratum-hunter/server
```

## 3. Create the database

```bash
createdb stratum_hunter
psql "postgresql://localhost/stratum_hunter" -f app/db/schema.sql
```

Verify the objects exist:

```bash
psql "postgresql://localhost/stratum_hunter" \
  -c "\dt" \
  -c "SELECT count(*) FROM v_stratum_candidates;"
```

The second query must return `0` on a fresh database, not an error.

## 4. Download and load the Spansh dump

```bash
mkdir -p data
curl -L -C - -o data/galaxy.json.gz \
  https://downloads.spansh.co.uk/galaxy.json.gz
```

`-C -` resumes a partial download; keep using it if the transfer is interrupted.

Load with `--fresh` once, so the loader uses direct `COPY`:

```bash
export DATABASE_URL="postgresql://localhost/stratum_hunter"
python -m app.db.loaders.spansh \
  --dsn "$DATABASE_URL" \
  --galaxy data/galaxy.json.gz \
  --fresh \
  --batch-size 5000
```

The run is recorded in `ingest_runs`. Check it before continuing:

```bash
psql "$DATABASE_URL" -c \
  "SELECT status, records_read, systems_written, bodies_written, finished_at
     FROM ingest_runs ORDER BY started_at DESC LIMIT 1;"
```

`status` must be `completed`, `bodies_written` must be greater than zero, and
`records_read` should be close to the number of systems in the dump.

After a full load, run `ANALYZE` so the planner has statistics:

```bash
psql "$DATABASE_URL" -c "ANALYZE systems; ANALYZE bodies;"
```

## 5. Start the service

Create `.env` from `.env.example` and set at minimum:

```bash
STRATUM_DATABASE_URL=postgresql://localhost/stratum_hunter
STRATUM_JWT_SECRET=<long random value>
STRATUM_API_KEYS=<comma-separated client keys>
```

`STRATUM_API_KEYS` is required for `/auth`; without it the key exchange always
rejects. The Inara variables are optional and only used as a single-user
fallback.

```bash
set -a; . ./.env; set +a          # bash/zsh; or configure your process manager
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Quick check:

```bash
curl -s http://127.0.0.1:8000/health
curl -s "http://127.0.0.1:8000/systems?q=Sol&limit=5"
```

## 6. Run the phase 0 gate

```bash
python scripts/phase0_gate.py \
  --base-url http://127.0.0.1:8000 \
  --dsn "$DATABASE_URL" \
  --samples 50
```

The script checks:

* `v_stratum_candidates` count is at least 100;
* p95 latency for `/health`, two `/systems` searches, `/candidates` and
  `/bodies` is below 100 ms.

Exit code 0 means the phase 0 gate is satisfied. A `SLOW` verdict usually means
the dump was loaded without `ANALYZE`, the database is still cache-cold, or the
service shares a machine with the load.

If the machine is slower than expected, run the gate twice: the first run warms
the PostgreSQL page cache and the second is the number that counts. Record both
results in `docs/phase0.md`.

## 7. Live integration checks

Run these only on a machine where the hosts answer without Cloudflare 403.

### Spansh route

```bash
curl -s -X POST http://127.0.0.1:8000/route \
  -H 'Content-Type: application/json' \
  -d '{"from":"Sol","to":"Colonia","range":50,"efficiency":60}'
```

Expect a `job` value; then poll `GET /route/{job}` until `state` leaves
`queued`. This confirms both the submission form and the result proxy.

### Inara push

```bash
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/auth \
  -H 'Content-Type: application/json' \
  -d '{"api_key":"<one of STRATUM_API_KEYS>"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
```

Then push one benign event with your own Inara credentials in the request body.
A successful push confirms the v1 envelope, batching and header handling.

### EDSM

EDSM integration is phase 1 work. Record whether the deployment host reaches
`https://www.edsm.net/api-v1/system?systemName=Sol` without a 403; if it does
not, EDSM stays optional and the client keeps using the local journal.

## 8. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Loader exits with `psycopg` import error | `psycopg[binary,pool]` not installed in the active environment |
| `ingest_runs.status = failed` | Read the `error` column; the loader rolls back the failed batch |
| `candidates = 0` after a load | Wrong file passed to `--systems` instead of `--galaxy` |
| `/candidates` returns 500 | Schema not applied, or view/table out of sync with the loader predicate |
| `/auth` returns 401 | `STRATUM_API_KEYS` empty, or the key was not restarted into the process |
| Gate p95 over 100 ms | Stale planner statistics, cold cache, or a remote database link |
