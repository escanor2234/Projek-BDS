-- BioTrack PostgreSQL + PostGIS Schema (3NF + Yearly Range Partitioning on event_year)
CREATE EXTENSION IF NOT EXISTS postgis;

-- 1. Normalized Taxonomy Table
CREATE TABLE IF NOT EXISTS taxa (
    taxon_key       TEXT PRIMARY KEY,
    scientific_name TEXT NOT NULL,
    taxon_rank      TEXT,
    kingdom         TEXT,
    phylum          TEXT,
    class           TEXT,
    order_name      TEXT,
    family          TEXT,
    genus           TEXT,
    species         TEXT,
    species_key     TEXT
);

CREATE INDEX IF NOT EXISTS idx_taxa_kingdom_species ON taxa (kingdom, species);
CREATE INDEX IF NOT EXISTS idx_taxa_kingdom_family  ON taxa (kingdom, family);
CREATE INDEX IF NOT EXISTS idx_taxa_scientific_name ON taxa (scientific_name);

-- 2. Provenance / Datasets Table
CREATE TABLE IF NOT EXISTS datasets (
    dataset_key        TEXT PRIMARY KEY,
    publishing_org_key TEXT NOT NULL,
    license            TEXT NOT NULL
);

-- 3. Core Occurrences Table (PARTITIONED BY RANGE on event_year: 2023, 2024, 2025)
CREATE TABLE IF NOT EXISTS occurrences (
    gbif_id           BIGINT NOT NULL,
    taxon_key         TEXT NOT NULL REFERENCES taxa(taxon_key),
    dataset_key       TEXT NOT NULL REFERENCES datasets(dataset_key),
    event_date        DATE NOT NULL,
    event_year        SMALLINT NOT NULL,
    event_month       SMALLINT,
    event_day         SMALLINT,
    decimal_latitude  DOUBLE PRECISION NOT NULL,
    decimal_longitude DOUBLE PRECISION NOT NULL,
    state_province    TEXT NOT NULL DEFAULT 'UNKNOWN',
    basis_of_record   TEXT NOT NULL,
    occurrence_status TEXT NOT NULL,
    extra_attributes  JSONB DEFAULT '{}'::jsonb,
    geom              GEOMETRY(Point, 4326) GENERATED ALWAYS AS (
                          ST_SetSRID(ST_MakePoint(decimal_longitude, decimal_latitude), 4326)
                      ) STORED,
    PRIMARY KEY (gbif_id, event_year)
) PARTITION BY RANGE (event_year);

CREATE TABLE IF NOT EXISTS occurrences_2023 PARTITION OF occurrences
    FOR VALUES FROM (2023) TO (2024);

CREATE TABLE IF NOT EXISTS occurrences_2024 PARTITION OF occurrences
    FOR VALUES FROM (2024) TO (2025);

CREATE TABLE IF NOT EXISTS occurrences_2025 PARTITION OF occurrences
    FOR VALUES FROM (2025) TO (2026);

CREATE TABLE IF NOT EXISTS occurrences_default PARTITION OF occurrences DEFAULT;

-- Indexes (automatically propagated to all partitions)
CREATE INDEX IF NOT EXISTS idx_occ_taxon_year ON occurrences (taxon_key, event_year);
CREATE INDEX IF NOT EXISTS idx_occ_event_date ON occurrences (event_date);
CREATE INDEX IF NOT EXISTS idx_occ_province   ON occurrences (state_province);
CREATE INDEX IF NOT EXISTS idx_occ_geom_gist  ON occurrences USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_occ_geog_gist  ON occurrences USING GIST ((geom::geography));

-- 4. Raw / Bronze Layer: verbatim GBIF row + lineage (for reconstruction test)
CREATE TABLE IF NOT EXISTS occurrence_raw (
    gbif_id      BIGINT PRIMARY KEY,
    payload      JSONB NOT NULL,
    source_file  TEXT NOT NULL,
    source_row   INTEGER,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_raw_source_file ON occurrence_raw (source_file);

-- 5. Transactional Outbox & Synchronization Audit Tables (for E6)
CREATE TABLE IF NOT EXISTS sync_outbox (
    event_id   BIGSERIAL PRIMARY KEY,
    gbif_id    BIGINT NOT NULL,
    operation  TEXT NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    payload    JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status     TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'PROCESSED', 'FAILED'))
);

CREATE INDEX IF NOT EXISTS idx_outbox_pending ON sync_outbox (status, event_id)
    WHERE status = 'PENDING';

CREATE TABLE IF NOT EXISTS sync_status (
    event_id    BIGINT NOT NULL REFERENCES sync_outbox(event_id) ON DELETE CASCADE,
    target_db   TEXT NOT NULL CHECK (target_db IN ('mongodb', 'clickhouse')),
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sync_lag_ms DOUBLE PRECISION NOT NULL,
    attempts    INT NOT NULL DEFAULT 1,
    error       TEXT,
    PRIMARY KEY (event_id, target_db)
);
