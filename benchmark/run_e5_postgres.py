"""Re-run PostgreSQL E5 Spatial Filter benchmark with idx_occ_geog_gist.

Updates only the matching E5.1 / E5.2 / E5.3 row in
benchmark/results/postgres_metrics.csv without touching E1-E4, E7, or E8.
"""

import argparse
import csv
import os
import time
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv

load_dotenv()

CSV_PATH = Path("benchmark/results/postgres_metrics.csv")


def get_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", os.getenv("POSTGRES_PORT", "15432"))
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def run_e5(scale: str = "900K", suffix: str = "3", iterations: int = 20) -> None:
    sql = """
        SELECT o.gbif_id, o.decimal_latitude, o.decimal_longitude
        FROM occurrences o
        WHERE ST_DWithin(
            o.geom::geography,
            ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography,
            %s
        )
        LIMIT 1000
    """
    params = (110.3695, -7.7956, 50000)

    latencies = []
    last_count = 0
    with psycopg.connect(get_dsn()) as conn:
        with conn.cursor() as cur:
            # Warmup 2x
            for _ in range(2):
                cur.execute(sql, params)
                cur.fetchall()

            t_start = time.perf_counter()
            for _ in range(iterations):
                t0 = time.perf_counter()
                cur.execute(sql, params)
                rows = cur.fetchall()
                latencies.append((time.perf_counter() - t0) * 1000.0)
                last_count = len(rows)
            total_s = time.perf_counter() - t_start

    throughput = round(iterations / total_s, 2)
    avg_ms = round(float(np.mean(latencies)), 3)
    p95_ms = round(float(np.percentile(latencies, 95)), 3)

    kode = f"E5.{suffix}"
    with open(CSV_PATH, "r", newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        all_rows = list(reader)

    updated = False
    for row in all_rows:
        if row.get("kode") == kode:
            row["read_throughput"] = str(throughput)
            row["latency_avg_ms"] = str(avg_ms)
            row["latency_p95_ms"] = str(p95_ms)
            row["correctness"] = str(last_count)
            updated = True

    if updated:
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(all_rows)

    print(f"[{kode} - {scale}] throughput={throughput} req/s, avg={avg_ms} ms, p95={p95_ms} ms, rows={last_count} (updated={updated})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", default="900K", choices=["300K", "600K", "900K"])
    args = parser.parse_args()
    suffix_map = {"300K": "1", "600K": "2", "900K": "3"}
    run_e5(scale=args.scale, suffix=suffix_map[args.scale])
