-- BioTrack ClickHouse Columnar OLAP Schema (Yearly Partitioning on event_year + ReplacingMergeTree)
CREATE DATABASE IF NOT EXISTS biotrack;

CREATE TABLE IF NOT EXISTS biotrack.fact_occurrences (
    gbif_id          Int64,
    event_date       Date,
    event_year       UInt16,
    event_month      UInt8,
    taxon_key        String,
    kingdom          LowCardinality(String),
    phylum           LowCardinality(String),
    class            LowCardinality(String),
    order_name       LowCardinality(String),
    family           LowCardinality(String),
    genus            LowCardinality(String),
    species          LowCardinality(String),
    state_province   LowCardinality(String),
    basis_of_record  LowCardinality(String),
    dataset_key      LowCardinality(String),
    individual_count Int32,
    record_version   UInt32 DEFAULT 1
)
ENGINE = ReplacingMergeTree(record_version)
PARTITION BY event_year
ORDER BY (kingdom, species, event_year, gbif_id)
SETTINGS index_granularity = 8192;
