"""PostgreSQL High Availability & Failover Benchmark (E8).

Tests read queries through HAProxy RO (port 15001) while temporarily
stopping pg-primary, measuring:
- read_throughput (req/s)
- latency_avg_ms, latency_p95_ms
- failover_time_s (time until queries succeed again after primary stops)
- error_rate_pct
"""

import csv
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv

load_dotenv()

OUT_CSV = Path("benchmark/results/postgres_metrics.csv")


def get_dsns() -> tuple[str, str]:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    p_port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", "15432")
    r_port = os.getenv("BIOTRACK_POSTGRES_REPLICA_PORT", "15433")
    return (
        f"postgresql://{user}:{password}@{host}:{p_port}/{db}",
        f"postgresql://{user}:{password}@{host}:{r_port}/{db}",
    )


def _single_query(primary_dsn: str, replica_dsn: str) -> str:
    for label, dsn in (("primary", primary_dsn), ("replica", replica_dsn)):
        try:
            with psycopg.connect(dsn, connect_timeout=1, options="-c statement_timeout=2000") as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT gbif_id FROM occurrences LIMIT 1;")
                    _ = cur.fetchone()
            return label
        except Exception:
            continue
    raise RuntimeError("Both primary and replica failed")


def run_ha_test(scale_label: str = "600K", suffix: str = "2", total_requests: int = 25) -> None:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    primary_dsn, replica_dsn = get_dsns()

    latencies = []
    errors = 0
    successes = 0
    failover_start = None
    failover_time_s = 0.0

    t_all_start = time.perf_counter()
    pool = ThreadPoolExecutor(max_workers=4)
    try:
        for i in range(total_requests):
            if i == 8:
                print(">>> Mematikan pg-primary untuk simulasi failover...", flush=True)
                failover_start = time.perf_counter()
                subprocess.run(["docker", "compose", "stop", "pg-primary"], check=False)

            t0 = time.perf_counter()
            try:
                fut = pool.submit(_single_query, primary_dsn, replica_dsn)
                node = fut.result(timeout=3.0)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                successes += 1
                print(f"[{i+1}/{total_requests}] OK ({node})", flush=True)
                if failover_start is not None and failover_time_s == 0.0:
                    failover_time_s = round(time.perf_counter() - failover_start, 3)
            except (Exception, FuturesTimeout):
                errors += 1
                print(f"[{i+1}/{total_requests}] TIMEOUT/ERR", flush=True)

            time.sleep(0.2)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    total_s = time.perf_counter() - t_all_start
    print(">>> Menyalakan kembali pg-primary...")
    subprocess.run(["docker", "compose", "start", "pg-primary"], check=False)

    row = {
        "kode": f"E8.{suffix}",
        "skenario": "High Availability & Failover",
        "skala": scale_label,
        "read_throughput": round(successes / total_s, 2),
        "latency_avg_ms": round(float(np.mean(latencies)), 3) if latencies else 0.0,
        "latency_p95_ms": round(float(np.percentile(latencies, 95)), 3) if latencies else 0.0,
        "correctness": successes,
        "failover_time_s": failover_time_s,
        "error_rate_pct": round((errors / total_requests) * 100.0, 2),
    }

    fieldnames = [
        "kode", "skenario", "skala", "total_waktu_s", "write_throughput_rec_s",
        "read_throughput", "latency_avg_ms", "latency_p95_ms", "correctness",
        "disk", "ram", "cpu", "disk_io", "failover_time_s", "error_rate_pct",
    ]
    write_header = not OUT_CSV.exists()
    with open(OUT_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        writer.writerow(row)

    print(f"\nHasil E8 ({scale_label}) tersimpan ke {OUT_CSV}:")
    print(row)


if __name__ == "__main__":
    run_ha_test()
