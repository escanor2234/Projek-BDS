"""Transactional Outbox Sync Worker (Hub-and-Spoke Polling CDC).

Reads PENDING events from PostgreSQL `sync_outbox` using FOR UPDATE SKIP LOCKED,
fans out idempotently to MongoDB (`observation_metadata`) and ClickHouse (`fact_occurrences`),
and records `sync_lag_ms` + `attempts` into PostgreSQL `sync_status`.
"""

import os
import time
from datetime import datetime, timezone
from typing import Any

import clickhouse_connect
import psycopg
from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne

load_dotenv()


def get_pg_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", "15432")
    user = os.getenv("POSTGRES_USER", "biotrack")
    pw = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{pw}@{host}:{port}/{db}"


def get_mongo_col():
    host = os.getenv("MONGO_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_MONGO_PORT", "37017")
    user = os.getenv("MONGO_INITDB_ROOT_USERNAME", "biotrack")
    pw = os.getenv("MONGO_INITDB_ROOT_PASSWORD", "biotrack_pass")
    db = os.getenv("MONGO_DB", "biotrack")
    client = MongoClient(f"mongodb://{user}:{pw}@{host}:{port}/?authSource=admin&directConnection=true")
    return client[db]["observation_metadata"]


def get_ch_client():
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(os.getenv("BIOTRACK_CLICKHOUSE_HTTP_PORT", "18123")),
        username=os.getenv("CLICKHOUSE_USER", "biotrack"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
        database=os.getenv("CLICKHOUSE_DB", "biotrack"),
    )


def _sync_to_mongo(col, events: list[tuple[int, int, dict[str, Any], datetime]], max_retries: int = 3) -> tuple[bool, int, str | None]:
    ops = []
    for _, gbif_id, payload, _ in events:
        doc = {
            "_id": int(gbif_id),
            "gbif_id": int(gbif_id),
            "taxonomy": {
                "kingdom": payload.get("kingdom"),
                "species": payload.get("species"),
                "scientificName": payload.get("scientificName"),
            },
            "location": {
                "type": "Point",
                "coordinates": [float(payload["decimalLongitude"]), float(payload["decimalLatitude"])],
                "stateProvince": payload.get("stateProvince", "UNKNOWN"),
            },
            "event_date": payload.get("event_date"),
            "event_year": int(payload.get("event_year", 2024)),
        }
        ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": doc}, upsert=True))

    for attempt in range(1, max_retries + 1):
        try:
            if ops:
                col.bulk_write(ops, ordered=False)
            return True, attempt, None
        except Exception as e:
            if attempt == max_retries:
                return False, attempt, str(e)
            time.sleep(0.1 * attempt)
    return False, max_retries, "Unknown error"


def _sync_to_clickhouse(ch, events: list[tuple[int, int, dict[str, Any], datetime]], max_retries: int = 3) -> tuple[bool, int, str | None]:
    cols = [
        "gbif_id", "event_date", "event_year", "event_month",
        "kingdom", "phylum", "class_name", "order_name", "family", "genus", "species",
        "scientific_name", "state_province", "basis_of_record", "occurrence_status",
        "individual_count", "decimal_latitude", "decimal_longitude",
    ]
    rows = []
    for _, gbif_id, payload, _ in events:
        ev_date = datetime.strptime(payload.get("event_date", "2024-01-01"), "%Y-%m-%d").date()
        rows.append([
            int(gbif_id),
            ev_date,
            int(payload.get("event_year", ev_date.year)),
            int(payload.get("event_month", ev_date.month)),
            str(payload.get("kingdom") or ""),
            str(payload.get("phylum") or ""),
            str(payload.get("class") or ""),
            str(payload.get("order") or ""),
            str(payload.get("family") or ""),
            str(payload.get("genus") or ""),
            str(payload.get("species") or ""),
            str(payload.get("scientificName") or ""),
            str(payload.get("stateProvince") or "UNKNOWN"),
            str(payload.get("basisOfRecord") or "HUMAN_OBSERVATION"),
            str(payload.get("occurrenceStatus") or "PRESENT"),
            int(payload.get("individualCount") or 1),
            float(payload["decimalLatitude"]),
            float(payload["decimalLongitude"]),
        ])

    for attempt in range(1, max_retries + 1):
        try:
            if rows:
                ch.insert("fact_occurrences", rows, column_names=cols)
            return True, attempt, None
        except Exception as e:
            if attempt == max_retries:
                return False, attempt, str(e)
            time.sleep(0.1 * attempt)
    return False, max_retries, "Unknown error"


def process_once(batch_size: int = 100) -> int:
    mongo_col = get_mongo_col()
    ch_client = get_ch_client()

    with psycopg.connect(get_pg_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT event_id, gbif_id, payload, created_at
                FROM sync_outbox
                WHERE status = 'PENDING'
                ORDER BY event_id
                LIMIT %s
                FOR UPDATE SKIP LOCKED
                """,
                (batch_size,),
            )
            events = cur.fetchall()
            if not events:
                return 0

            ok_m, att_m, err_m = _sync_to_mongo(mongo_col, events)
            t_mongo = datetime.now(timezone.utc)

            ok_c, att_c, err_c = _sync_to_clickhouse(ch_client, events)
            t_ch = datetime.now(timezone.utc)

            for event_id, _, _, created_at in events:
                lag_m = (t_mongo - created_at).total_seconds() * 1000.0
                lag_c = (t_ch - created_at).total_seconds() * 1000.0

                cur.execute(
                    """
                    INSERT INTO sync_status (event_id, target_db, applied_at, sync_lag_ms, attempts, error)
                    VALUES (%s, 'mongodb', %s, %s, %s, %s)
                    ON CONFLICT (event_id, target_db) DO UPDATE
                    SET applied_at = EXCLUDED.applied_at, sync_lag_ms = EXCLUDED.sync_lag_ms,
                        attempts = EXCLUDED.attempts, error = EXCLUDED.error
                    """,
                    (event_id, t_mongo, round(lag_m, 3), att_m, err_m),
                )
                cur.execute(
                    """
                    INSERT INTO sync_status (event_id, target_db, applied_at, sync_lag_ms, attempts, error)
                    VALUES (%s, 'clickhouse', %s, %s, %s, %s)
                    ON CONFLICT (event_id, target_db) DO UPDATE
                    SET applied_at = EXCLUDED.applied_at, sync_lag_ms = EXCLUDED.sync_lag_ms,
                        attempts = EXCLUDED.attempts, error = EXCLUDED.error
                    """,
                    (event_id, t_ch, round(lag_c, 3), att_c, err_c),
                )

                new_status = "PROCESSED" if (ok_m and ok_c) else "FAILED"
                cur.execute("UPDATE sync_outbox SET status = %s WHERE event_id = %s", (new_status, event_id))

        conn.commit()
    return len(events)


def run_worker(poll_interval_s: float = 0.05) -> None:
    print("Sync Worker berjalan (Ctrl+C untuk berhenti)...", flush=True)
    while True:
        processed = process_once()
        if processed == 0:
            time.sleep(poll_interval_s)
        else:
            print(f"[SyncWorker] Processed {processed} events", flush=True)


if __name__ == "__main__":
    run_worker()
