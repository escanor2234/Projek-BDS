#!/bin/sh
set -eu

for attempt in $(seq 1 12); do
    if clickhouse-client --host clickhouse --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" \
        --database "$CLICKHOUSE_DB" --distributed_ddl_task_timeout 15 --query "
        CREATE TABLE IF NOT EXISTS replication_demo ON CLUSTER gbif (id UInt64)
        ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/{database}/replication_demo', '{replica}')
        ORDER BY id"; then
        exit 0
    fi
    sleep 2
done

exit 1
