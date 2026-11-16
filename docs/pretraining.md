# Pre-training loop

The static candidate filter is a hypothesis. It was derived from 208 confirmed
Stratum Tectonicas finds and 940 high-metal-content control bodies, and it is
good enough to rank targets, but it has never been tested on bodies chosen
*before* the fact. This document describes the loop that closes that gap.

The loop lives in `server/app/pretraining/` and is deliberately independent of
the API: it reads and writes plain JSON Lines, so it works offline and the files
can be committed, copied between machines and diffed.

```text
propose  ->  fly / scan  ->  report  ->  ingest  ->  fit  ->  propose ...
```

## 1. Propose a batch

Runs on the machine with outbound access (it queries Spansh):

```bash
cd server
python -m app.pretraining propose \
  --distance-min 3000 --distance-max 3400 \
  --pages 25 --count 10 --radius 150 --max-arrival 5000 \
  --markdown ../docs/pretraining_batch_02.md \
  --json ../docs/pretraining_batch_02.json
```

What it does:

1. searches Spansh for landable HMC bodies with thin ammonia / CO2 / SO2
   atmospheres in the requested shell around Sol;
2. re-applies the candidate rule locally, because Spansh silently ignores
   filter keys it does not recognise;
3. keeps the densest 150 ly neighbourhood so the trip is one compact loop
   instead of ten separate expeditions;
4. drops systems whose closest candidate is more than `--max-arrival` ls away
   (a 40 000 ls supercruise buys one observation and costs an hour);
5. ranks by candidate count, then by supercruise time, and writes a flight
   sheet plus a machine-readable batch.

`--no-compact` picks the best systems anywhere in the shell. `--min-gravity`,
`--max-gravity`, `--min-temperature`, `--max-temperature` and `--max-pressure`
override the bands, so a later refit can be flight-tested before it is baked
into the loader.

## 2. Fly and read the planet

For every body in the sheet:

1. jump to the system in the sheet;
2. open the system map, select the body, and read the planet data panel:
   atmosphere, surface gravity, surface temperature, surface pressure;
3. if the body has biological signals, land a DSS probe and read the genus
   list (`Stratum Tectonicas` is the target; other `Stratum` species are the
   usual false positive).

The interesting cases are the ones the sheet gets wrong. A body inside the
"high confidence" band with no Stratum is worth more than another hit.

## 3. Report the result

Type one line per checked body, grouped by system:

```text
SYSTEM: NGC 6546 Sector ER-U b3-2
NGC 6546 Sector ER-U b3-2 4 | Thin Ammonia | 0.173 | 185.2 | 0.04103 | yes | Stratum
NGC 6546 Sector ER-U b3-2 5 | Thin Carbon dioxide | 0.201 | 189.5 | 0.0555 | no | -

SYSTEM: Red Spider Sector EL-P b5-1
Red Spider Sector EL-P b5-1 2 | Thin Ammonia | 0.31 | 172.0 | 0.004 | no | Bacterium
```

Field rules:

| Field | Meaning | Accepted forms |
|---|---|---|
| body | full body name from the nav panel | any text |
| atmosphere | planet data panel | `Thin Ammonia`, `Thin Carbon dioxide`, `Thin Sulphur dioxide` |
| gravity | surface gravity in G | `0.173`, `0.173G`, `g=0.173` |
| temperature | surface temperature in K | `185.2`, `185.2 K`, `T=189,5` |
| pressure | surface pressure in atm | `0.04103`, `0.04103 atm` |
| present | Stratum Tectonicas found | `yes`/`no`, `true`/`false`, `1`/`0`, `да`/`нет` |
| genus | what the DSS listed | `Stratum`, `Stratum, Bacterium`, or `-` |

`#` starts a comment; blank lines are ignored; several `SYSTEM:` blocks can be
pasted at once. A body that was **not** checked must not appear — a missing row
means "not visited", never "not present".

## 4. Ingest

```bash
python -m app.pretraining ingest --file ../docs/flight_report_01.txt
```

Or, on the machine that has the game logs, skip the typing entirely:

```bash
python -m app.pretraining ingest-journal "C:/Users/<name>/Saved Games/Frontier Developments/Elite Dangerous"
```

The journal reader reconstructs bodies from `Scan` (planet class, atmosphere,
gravity, temperature, pressure — `SurfaceGravity` is m/s² and is divided by
9.80665), `SAASignalsFound` (genus list) and `ScanOrganic` (analysed species).
Bodies without a DSS scan are skipped, because "not scanned" is not evidence.

Both paths write to `server/data/observations.jsonl` (`--store` overrides it).
The log is append-only and last-write-wins per body name, so re-checking a body
replaces the earlier record instead of double counting it.

## 5. Refit

```bash
python -m app.pretraining fit
python -m app.pretraining fit --min-recall 0.95 --min-sample 40
```

Output:

* the baseline metrics of the current static predicate;
* a temperature histogram (present / checked per 10 K band), which is the
  most useful single diagnostic;
* the best variant from a small grid over temperature ceiling, pressure
  ceiling and gravity band, ranked by F1 with a recall floor.

Every proportion is printed with a Wilson 95% confidence interval, because the
sample is small. Two caveats are part of the output on purpose:

* bodies a commander chose to visit are not a random sample, so precision
  overstates the blind hit rate of a trip;
* a genus-level label cannot separate `Stratum Tectonicas` from other `Stratum`
  species. Labels collected in game (`gaze`) are species-accurate; journal
  labels (`dss-genus`) are not.

A new rule is promoted only when its lower confidence bound beats the current
predicate on a sample of at least 40 checked bodies. Promotion means editing,
in one commit:

1. `server/app/db/loaders/spansh.py` — constants and `tier_from_values`;
2. `server/app/db/schema.sql` — partial indexes and `v_stratum_candidates`;
3. `README.md` and `docs/phase0.md` — the documented bands;
4. `server/tests/test_spansh_loader.py` — boundary tests.

## Effort and privacy

One batch is roughly 20 bodies in 8–10 systems, an evening of flying. The only
thing the loop needs is the planet data the game already shows; no telemetry,
no account, nothing leaves the machine except the Spansh search query, which
contains no commander data.
