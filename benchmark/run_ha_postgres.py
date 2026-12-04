"""PostgreSQL High Availability & Failover Benchmark (E8).

Tests read queries (p50, p95, p99) across primary -> replica failover
with configurable downtime durations (10s, 20s, 30s) and 1x INSERT
during downtime.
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

OUT_CSV = Path("benchmark/results/postgres_ha_downtime_metrics.csv")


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


def _single_read(primary_dsn: str, replica_dsn: str) -> str:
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


def _single_write_test(primary_dsn: str) -> str:
    try:
        with psycopg.connect(primary_dsn, connect_timeout=2, options="-c statement_timeout=2000") as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sync_outbox (gbif_id, operation, payload, status)
                    VALUES (999999999, 'INSERT', '{"test": true}'::jsonb, 'PENDING');
                    """
                )
            conn.commit()
        return "SUCCESS"
    except Exception:
        return "FAILED_AS_EXPECTED"


def run_ha_downtime(downtime_s: int = 10, scale_label: str = "900K") -> dict:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    primary_dsn, replica_dsn = get_dsns()

    latencies = []
    errors = 0
    successes = 0
    failover_time_s = 0.0
    write_status = "NOT_TESTED"

    pool = ThreadPoolExecutor(max_workers=4)
    t_all_start = time.perf_counter()
    try:
        # Fase 1: 5 request sebelum downtime
        for _ in range(5):
            t0 = time.perf_counter()
            try:
                fut = pool.submit(_single_read, primary_dsn, replica_dsn)
                fut.result(timeout=3.0)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                successes += 1
            except (Exception, FuturesTimeout):
                errors += 1
            time.sleep(0.2)

        # Fase 2: Matikan pg-primary selama downtime_s detik
        print(f">>> [PostgreSQL] Mematikan pg-primary selama {downtime_s}s...", flush=True)
        failover_start = time.perf_counter()
        subprocess.run(["docker", "compose", "stop", "pg-primary"], check=False)

        write_tested = False
        while (time.perf_counter() - failover_start) < downtime_s:
            if not write_tested:
                write_status = _single_write_test(primary_dsn)
                write_tested = True

            t0 = time.perf_counter()
            try:
                fut = pool.submit(_single_read, primary_dsn, replica_dsn)
                fut.result(timeout=3.0)
                latencies.append((time.perf_counter() - t0) * 1000.0)
                successes += 1
                if failover_time_s == 0.0:
                    failover_time_s = round(time.perf_counter() - failover_start, 3)
            except (Exception, FuturesTimeout):
                errors += 1
            time.sleep(0.5)

        print(">>> [PostgreSQL] Menyalakan kembali pg-primary...", flush=True)
        subprocess.run(["docker", "compose", "start", "pg-primary"], check=False)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    total_s = time.perf_counter() - t_all_start
    total_req = successes + errors
    row = {
        "database": "postgresql",
        "skala": scale_label,
        "downtime_s": downtime_s,
        "read_throughput": round(successes / total_s, 2) if total_s > 0 else 0.0,
        "latency_p50_ms": round(float(np.percentile(latencies, 50)), 3) if latencies else 0.0,
        "latency_p95_ms": round(float(np.percentile(latencies, 95)), 3) if latencies else 0.0,
        "latency_p99_ms": round(float(np.percentile(latencies, 99)), 3) if latencies else 0.0,
        "failover_time_s": failover_time_s,
        "error_rate_pct": round((errors / total_req) * 100.0, 2) if total_req > 0 else 0.0,
        "write_during_downtime": write_status,
    }

    write_header = not OUT_CSV.exists()
    with open(OUT_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if write_header:
            writer.writeheader()
        writer.writerow(row)
    print(row)
    return row


if __name__ == "__main__":
    for dt in (10, 20, 30):
        run_ha_downtime(downtime_s=dt)
        time.sleep(5)
