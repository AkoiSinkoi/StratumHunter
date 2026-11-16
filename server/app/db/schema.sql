-- Stratum Hunter -- PostgreSQL schema (phase 0)
--
-- Design notes
-- ------------
-- * Production store is PostgreSQL: the galaxy is read-only/bulk-loaded, while
--   users, API keys and Inara credentials are transactional and need concurrent
--   writes. DuckDB remains a good option for offline experiments, but it is not
--   the primary deployment target.
-- * `systems` is the full Spansh systems dump. `bodies` stores only bodies that
--   pass the static Stratum Tectonicas candidate filter; this keeps the table
--   near the planned ~6 GB instead of storing every planet in the galaxy.
-- * `was_discovered`, `was_mapped` and `was_footfalled` are nullable because
--   Spansh galaxy dumps do not contain those journal-only flags. The client
--   journal is authoritative for them. Do not interpret NULL as "untouched".
-- * ID64 values are stored as BIGINT for index/join performance. Elite IDs in
--   the current galaxy fit into signed 64-bit; if a future dump exceeds that,
--   migrate these columns to NUMERIC(20, 0).
-- * The schema is intentionally idempotent so it can be applied with
--   `psql -f schema.sql` on an empty or existing database.

BEGIN;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS systems (
    system_id64             BIGINT PRIMARY KEY,
    name                    TEXT NOT NULL,
    x                       DOUBLE PRECISION NOT NULL,
    y                       DOUBLE PRECISION NOT NULL,
    z                       DOUBLE PRECISION NOT NULL,
    allegiance              TEXT,
    government              TEXT,
    primary_economy         TEXT,
    secondary_economy       TEXT,
    security                TEXT,
    population              BIGINT,
    body_count              INTEGER,
    main_star_subtype       TEXT,
    main_star_spectral_class TEXT,
    updated_at              TIMESTAMPTZ,
    ingested_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS systems_name_idx
    ON systems (name);

-- Spatial lookups are not required by phase 0, but these indexes make the
-- eventual region/box filters cheap without changing the table layout.
CREATE INDEX IF NOT EXISTS systems_coords_idx
    ON systems (x, y, z);

CREATE TABLE IF NOT EXISTS bodies (
    body_id64           BIGINT PRIMARY KEY,
    system_id64         BIGINT NOT NULL REFERENCES systems (system_id64) ON DELETE CASCADE,
    body_id             INTEGER NOT NULL,
    name                TEXT NOT NULL,
    type                TEXT,
    sub_type            TEXT,
    is_landable         BOOLEAN,
    gravity             DOUBLE PRECISION,
    surface_temperature DOUBLE PRECISION,
    surface_pressure    DOUBLE PRECISION,
    atmosphere_type     TEXT,
    distance_to_arrival DOUBLE PRECISION,
    main_star           BOOLEAN,
    spectral_class      TEXT,
    luminosity          TEXT,
    solar_masses        DOUBLE PRECISION,
    solar_radius        DOUBLE PRECISION,
    earth_masses        DOUBLE PRECISION,
    radius              DOUBLE PRECISION,
    volcanism_type      TEXT,
    terraforming_state  TEXT,
    reserve_level       TEXT,
    was_discovered      BOOLEAN,
    was_mapped          BOOLEAN,
    was_footfalled      BOOLEAN,
    footfall_source     TEXT,
    updated_at          TIMESTAMPTZ,
    ingested_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (system_id64, body_id)
);

CREATE INDEX IF NOT EXISTS bodies_system_idx
    ON bodies (system_id64);

-- Partial index for the exact static candidate predicate. It is useful both
-- for /candidates and for the phase-1 EV planner. Unknown footfall (NULL) is
-- included because the server cannot prove that a body is untouched.
CREATE INDEX IF NOT EXISTS bodies_stratum_candidate_idx
    ON bodies (system_id64)
    WHERE is_landable IS TRUE
      AND type = 'Planet'
      AND sub_type = 'High metal content world'
      AND atmosphere_type IN (
          'Thin Ammonia',
          'Thin Carbon dioxide',
          'Thin Sulphur dioxide'
      )
      AND gravity BETWEEN 0.05 AND 0.61
      AND surface_temperature > 165
      AND surface_temperature <= 240
      AND surface_pressure < 0.10
      AND was_footfalled IS NOT TRUE;

-- Narrow sub-band of the predicate above. It reproduces the "high confidence"
-- tier from app/db/loaders/spansh.py: 165 < T <= 200 K, 0.15 <= g <= 0.45.
CREATE INDEX IF NOT EXISTS bodies_stratum_high_confidence_idx
    ON bodies (system_id64)
    WHERE is_landable IS TRUE
      AND type = 'Planet'
      AND sub_type = 'High metal content world'
      AND atmosphere_type IN (
          'Thin Ammonia',
          'Thin Carbon dioxide',
          'Thin Sulphur dioxide'
      )
      AND gravity BETWEEN 0.15 AND 0.45
      AND surface_temperature > 165
      AND surface_temperature <= 200
      AND surface_pressure < 0.10
      AND was_footfalled IS NOT TRUE;

CREATE TABLE IF NOT EXISTS neutron_graph (
    from_system_id64 BIGINT NOT NULL REFERENCES systems (system_id64) ON DELETE CASCADE,
    to_system_id64   BIGINT NOT NULL REFERENCES systems (system_id64) ON DELETE CASCADE,
    distance_ly      DOUBLE PRECISION NOT NULL,
    boost_type       TEXT NOT NULL CHECK (boost_type IN ('neutron', 'white_dwarf')),
    is_scoopable     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (from_system_id64, to_system_id64)
);

CREATE INDEX IF NOT EXISTS neutron_graph_to_idx
    ON neutron_graph (to_system_id64);

-- Private, transactional data. The application generates UUIDs so the schema
-- does not depend on pgcrypto/uuid-ossp being installed.
CREATE TABLE IF NOT EXISTS users (
    user_id                  UUID PRIMARY KEY,
    username                 TEXT NOT NULL UNIQUE,
    password_hash            TEXT NOT NULL,
    inara_api_key_encrypted  BYTEA,
    inara_key_nonce          BYTEA,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS api_keys (
    key_id      UUID PRIMARY KEY,
    user_id     UUID NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
    key_hash    TEXT NOT NULL UNIQUE,
    scopes      TEXT[] NOT NULL DEFAULT '{}',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS api_keys_user_idx
    ON api_keys (user_id);

CREATE TABLE IF NOT EXISTS ingest_runs (
    run_id           UUID PRIMARY KEY,
    source_path      TEXT NOT NULL,
    mode             TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    records_read     BIGINT NOT NULL DEFAULT 0,
    systems_written  BIGINT NOT NULL DEFAULT 0,
    bodies_written   BIGINT NOT NULL DEFAULT 0,
    bodies_skipped   BIGINT NOT NULL DEFAULT 0,
    last_system_id64 BIGINT,
    error            TEXT
);

CREATE INDEX IF NOT EXISTS ingest_runs_status_idx
    ON ingest_runs (status, started_at DESC);

-- Convenience view for API queries. The candidate predicate is repeated so the
-- view remains correct if `bodies` is later changed to store all planets.
CREATE OR REPLACE VIEW v_stratum_candidates AS
SELECT
    b.body_id64,
    b.system_id64,
    b.body_id,
    b.name,
    b.sub_type,
    b.is_landable,
    b.gravity,
    b.surface_temperature,
    b.surface_pressure,
    b.atmosphere_type,
    b.distance_to_arrival,
    b.was_discovered,
    b.was_mapped,
    b.was_footfalled,
    b.footfall_source,
    s.name AS system_name,
    s.x,
    s.y,
    s.z,
    s.main_star_subtype,
    s.main_star_spectral_class,
    CASE
        WHEN b.gravity BETWEEN 0.15 AND 0.45
         AND b.surface_temperature <= 200
        THEN 'high'
        ELSE 'standard'
    END AS stratum_tier
FROM bodies b
JOIN systems s USING (system_id64)
WHERE b.is_landable IS TRUE
  AND b.type = 'Planet'
  AND b.sub_type = 'High metal content world'
  AND b.atmosphere_type IN (
      'Thin Ammonia',
      'Thin Carbon dioxide',
      'Thin Sulphur dioxide'
  )
  AND b.gravity BETWEEN 0.05 AND 0.61
  AND b.surface_temperature > 165
  AND b.surface_temperature <= 240
  AND b.surface_pressure < 0.10
  AND b.was_footfalled IS NOT TRUE;

INSERT INTO schema_migrations (version)
VALUES (1)
ON CONFLICT (version) DO NOTHING;

COMMIT;
