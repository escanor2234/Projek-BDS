#!/bin/sh
set -eu

for attempt in $(seq 1 12); do
    if clickhouse-client --host clickhouse --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" \
        --database "$CLICKHOUSE_DB" --distributed_ddl_task_timeout 30 --multiquery --query "
        CREATE TABLE IF NOT EXISTS replication_demo ON CLUSTER gbif (id UInt64)
        ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/{database}/replication_demo', '{replica}')
        ORDER BY id;

        CREATE TABLE IF NOT EXISTS fact_occurrences ON CLUSTER gbif (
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
        "; then
        exit 0
    fi
    sleep 2
done

exit 1
