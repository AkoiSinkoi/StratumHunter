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
* `/candidates` may offer `was_footfalled=false` only as "not known to be
  visited" unless the client uploads its own verified journal data.
* The local client journal remains the authoritative source for first-logged
  decisions. This is why the architecture keeps private state local.

## Candidate filter

Bodies are stored only if they match:

* `type = Planet`, `subType = High metal content world`, `isLandable = true`;
* `atmosphereType` is one of `Thin Ammonia`, `Thin Carbon dioxide`,
  `Thin Sulphur dioxide`;
* `0.05 <= gravity <= 0.61`;
* `surfaceTemperature > 165`;
* `surfacePressure < 0.09`;
* `wasFootfalled` is not `true` (unknown is kept).

The same predicate is duplicated in `schema.sql` (partial index and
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
  much larger than the planned 6 GB.
