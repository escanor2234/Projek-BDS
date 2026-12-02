#!/bin/sh
set -eu

passfile=/run/postgres-replication/pgpass
umask 077
if [ ! -s "$passfile" ]; then
    password=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
    test "${#password}" -eq 64
    printf 'postgres:5432:replication:gbif_replicator:%s\n' "$password" > "$passfile.tmp"
    chown postgres:postgres "$passfile.tmp"
    mv "$passfile.tmp" "$passfile"
fi

export REPLICATION_PASSWORD=$(cut -d : -f 5 "$passfile")
test "${#REPLICATION_PASSWORD}" -eq 64
PGPASSWORD=$POSTGRES_PASSWORD psql -X -h postgres -U "$POSTGRES_USER" -d postgres \
    -v ON_ERROR_STOP=1 -f /opt/postgres-replication/role.sql
