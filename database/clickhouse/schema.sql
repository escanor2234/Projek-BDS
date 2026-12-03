-- BioTrack ClickHouse Replicated Columnar OLAP Schema
-- Aligned 100% with etl/load_clickhouse.py and ClickHouse cluster `gbif` (2 replicas + Keeper)

CREATE DATABASE IF NOT EXISTS biotrack ON CLUSTER gbif;

CREATE TABLE IF NOT EXISTS biotrack.fact_occurrences ON CLUSTER gbif (
    gbif_id           Int64,
    event_date        Date32,
    event_year        UInt16,
    event_month       UInt8,
    kingdom           LowCardinality(String),
    phylum            LowCardinality(String),
    class_name        LowCardinality(String),
    order_name        LowCardinality(String),
    family            LowCardinality(String),
    genus             LowCardinality(String),
    species           LowCardinality(String),
    scientific_name   String,
    state_province    LowCardinality(String),
    basis_of_record   LowCardinality(String),
    occurrence_status LowCardinality(String),
    individual_count  Int32,
    decimal_latitude  Float64,
    decimal_longitude Float64,
    record_version    UInt32 DEFAULT 1
)
ENGINE = ReplicatedReplacingMergeTree('/clickhouse/tables/{shard}/{database}/fact_occurrences', '{replica}', record_version)
PARTITION BY event_year
ORDER BY (kingdom, species, event_year, gbif_id)
SETTINGS index_granularity = 8192;
