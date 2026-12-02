#!/bin/sh
set -eu

if [ ! -s "$PGDATA/PG_VERSION" ]; then
    staging=$(mktemp -d "${PGDATA%/*}/.basebackup.XXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    chown postgres:postgres "$staging"
    gosu postgres pg_basebackup --pgdata="$staging" --wal-method=stream --write-recovery-conf --no-password \
        --dbname='host=postgres port=5432 user=gbif_replicator application_name=postgres-replica passfile=/run/postgres-replication/pgpass'
    mv -T "$staging" "$PGDATA"
    trap - EXIT
fi

# Never start a previously promoted standby as a second primary.
test -f "$PGDATA/standby.signal"
exec gosu postgres postgres -c hot_standby=on
