"""E6 Incremental Sync Benchmark (1,000 events via Transactional Outbox).

Inserts 1,000 test events into PostgreSQL `occurrences` + `sync_outbox`,
runs `sync/worker.py` (`process_once`) until all PENDING events are drained,
reconciles counts across PostgreSQL, MongoDB, and ClickHouse, and exports
metrics to `benchmark/results/e6_sync_metrics.csv`.
"""

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import numpy as np
import polars as pl
import psycopg
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sync.worker import get_ch_client, get_mongo_col, get_pg_dsn, process_once

load_dotenv()

OUT_CSV = Path("benchmark/results/e6_sync_metrics.csv")
TEST_OFFSET = 9_000_000_000  # Offset khusus agar tidak bentrok dengan gbif_id asli


def run_e6(num_events: int = 1000, parquet_path: Path = Path("data/processed/batch_1_300k.parquet")) -> None:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    df = pl.read_parquet(parquet_path).filter(
        pl.col("taxonKey").is_not_null() & pl.col("datasetKey").is_not_null()
    ).head(num_events)

    test_ids: list[int] = []
    print(f">>> [1/3] Memasukkan {num_events} event ke PostgreSQL + sync_outbox...", flush=True)
    t_start = time.perf_counter()

    # 1. Insert ke PostgreSQL + sync_outbox dalam transaksi
    with psycopg.connect(get_pg_dsn()) as conn:
        with conn.cursor() as cur:
            for idx, r in enumerate(df.iter_rows(named=True)):
                test_gid = TEST_OFFSET + idx
                test_ids.append(test_gid)
                ev_date = str(r["event_date"]) if r.get("event_date") is not None else "2024-01-01"
                ev_year = int(r["event_year"]) if r.get("event_year") is not None else 2024

                cur.execute(
                    """
                    INSERT INTO occurrences (
                        gbif_id, taxon_key, dataset_key, event_date, event_year,
                        decimal_latitude, decimal_longitude, state_province,
                        basis_of_record, occurrence_status
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (gbif_id, event_year) DO NOTHING
                    """,
                    (
                        test_gid, str(r["taxonKey"]), str(r["datasetKey"]),
                        ev_date, ev_year, float(r["decimalLatitude"]), float(r["decimalLongitude"]),
                        str(r.get("stateProvince") or "UNKNOWN"),
                        str(r.get("basisOfRecord") or "HUMAN_OBSERVATION"),
                        str(r.get("occurrenceStatus") or "PRESENT"),
                    ),
                )

                payload = {
                    "gbif_id": test_gid,
                    "event_date": ev_date,
                    "event_year": ev_year,
                    "event_month": int(r["event_month"]) if r.get("event_month") is not None else 1,
                    "kingdom": r.get("kingdom"),
                    "phylum": r.get("phylum"),
                    "class": r.get("class"),
                    "order": r.get("order"),
                    "family": r.get("family"),
                    "genus": r.get("genus"),
                    "species": r.get("species"),
                    "scientificName": r.get("scientificName"),
                    "stateProvince": r.get("stateProvince") or "UNKNOWN",
                    "basisOfRecord": r.get("basisOfRecord") or "HUMAN_OBSERVATION",
                    "occurrenceStatus": r.get("occurrenceStatus") or "PRESENT",
                    "individualCount": r.get("individualCount") or 1,
                    "decimalLatitude": float(r["decimalLatitude"]),
                    "decimalLongitude": float(r["decimalLongitude"]),
                }
                cur.execute(
                    """
                    INSERT INTO sync_outbox (gbif_id, operation, payload, status)
                    VALUES (%s, 'INSERT', %s::jsonb, 'PENDING')
                    """,
                    (test_gid, json.dumps(payload)),
                )
        conn.commit()

    # 2. Jalankan sync worker sampai semua PENDING selesai
    print(">>> [2/3] Menjalankan Sync Worker ke MongoDB & ClickHouse...", flush=True)
    total_processed = 0
    while True:
        n = process_once(batch_size=100)
        total_processed += n
        if n > 0:
            print(f"    Synced {total_processed}/{num_events} events...", flush=True)
        if n == 0:
            break

    print(">>> [3/3] Rekonsiliasi & hitung metrik...", flush=True)

    total_waktu_s = round(time.perf_counter() - t_start, 3)

    # 3. Ambil statistik sync_lag & retry dari sync_status
    with psycopg.connect(get_pg_dsn()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.sync_lag_ms, s.attempts, s.error
                FROM sync_status s
                JOIN sync_outbox o ON s.event_id = o.event_id
                WHERE o.gbif_id >= %s
                """,
                (TEST_OFFSET,),
            )
            rows = cur.fetchall()

    lags = [r[0] for r in rows]
    retries = sum(max(0, r[1] - 1) for r in rows)
    errors = sum(1 for r in rows if r[2] is not None)

    # 4. Rekonsiliasi jumlah di MongoDB & ClickHouse
    mongo_col = get_mongo_col()
    mongo_count = mongo_col.count_documents({"gbif_id": {"$gte": TEST_OFFSET, "$lt": TEST_OFFSET + num_events}})

    ch = get_ch_client()
    ch_count = ch.query(f"SELECT count(DISTINCT gbif_id) FROM fact_occurrences WHERE gbif_id >= {TEST_OFFSET}").result_rows[0][0]

    mismatch = abs(num_events - mongo_count) + abs(num_events - ch_count)

    result = {
        "kode": "E6.1",
        "skenario": "Incremental Sync",
        "skala": f"{num_events} Event",
        "total_waktu_s": total_waktu_s,
        "write_throughput_evt_s": round(num_events / total_waktu_s, 2),
        "correctness": min(mongo_count, ch_count),
        "sync_lag_p50_ms": round(float(np.percentile(lags, 50)), 3) if lags else 0.0,
        "sync_lag_p95_ms": round(float(np.percentile(lags, 95)), 3) if lags else 0.0,
        "sync_lag_p99_ms": round(float(np.percentile(lags, 99)), 3) if lags else 0.0,
        "mismatch": mismatch,
        "retry": retries,
        "error_rate_pct": round((errors / len(rows)) * 100.0, 2) if rows else 0.0,
    }

    write_header = not OUT_CSV.exists()
    with open(OUT_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(result.keys()))
        if write_header:
            writer.writeheader()
        writer.writerow(result)

    print(f"\nHasil E6 tersimpan ke {OUT_CSV}:")
    print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="E6 Incremental Sync Benchmark")
    parser.add_argument("--events", type=int, default=1000)
    args = parser.parse_args()
    run_e6(num_events=args.events)
