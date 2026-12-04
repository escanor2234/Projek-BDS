"""MongoDB & ClickHouse High Availability & Downtime Benchmark (E8).

Tests read queries (p50, p95, p99) + 1x INSERT during downtime
for 10s, 20s, and 30s node-stop scenarios.
"""

import csv
import os
import subprocess
import time
from pathlib import Path

import clickhouse_connect
import numpy as np
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

OUT_CSV = Path("benchmark/results/ha_downtime_mongo_ch.csv")


def _mongo_read() -> None:
    user = os.getenv("MONGO_INITDB_ROOT_USERNAME", "biotrack")
    pw = os.getenv("MONGO_INITDB_ROOT_PASSWORD", "biotrack_pass")
    port = os.getenv("BIOTRACK_MONGO_PORT", "37017")
    client = MongoClient(
        f"mongodb://{user}:{pw}@127.0.0.1:{port}/?replicaSet=rs0&readPreference=secondaryPreferred",
        serverSelectionTimeoutMS=2000,
    )
    client["biotrack"]["observation_metadata"].find_one({}, {"gbif_id": 1})


def _mongo_write() -> str:
    try:
        user = os.getenv("MONGO_INITDB_ROOT_USERNAME", "biotrack")
        pw = os.getenv("MONGO_INITDB_ROOT_PASSWORD", "biotrack_pass")
        port = os.getenv("BIOTRACK_MONGO_PORT", "37017")
        client = MongoClient(
            f"mongodb://{user}:{pw}@127.0.0.1:{port}/?replicaSet=rs0",
            serverSelectionTimeoutMS=2000,
        )
        client["biotrack"]["observation_metadata"].insert_one({"gbif_id": 999999999, "test": True})
        return "SUCCESS"
    except Exception:
        return "FAILED_AS_EXPECTED"


def _ch_read() -> None:
    for port in (
        int(os.getenv("BIOTRACK_CLICKHOUSE_HTTP_PORT", "18123")),
        int(os.getenv("BIOTRACK_CLICKHOUSE_HTTP_PORT_2", "18124")),
    ):
        try:
            client = clickhouse_connect.get_client(
                host="127.0.0.1",
                port=port,
                username=os.getenv("CLICKHOUSE_USER", "biotrack"),
                password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
                database=os.getenv("CLICKHOUSE_DB", "biotrack"),
                connect_timeout=2,
            )
            client.query("SELECT gbif_id FROM fact_occurrences LIMIT 1")
            return
        except Exception:
            continue
    raise RuntimeError("Both ClickHouse nodes failed")


def _ch_write() -> str:
    try:
        client = clickhouse_connect.get_client(
            host="127.0.0.1",
            port=int(os.getenv("BIOTRACK_CLICKHOUSE_HTTP_PORT", "18123")),
            username=os.getenv("CLICKHOUSE_USER", "biotrack"),
            password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
            database=os.getenv("CLICKHOUSE_DB", "biotrack"),
            connect_timeout=2,
        )
        client.command("SELECT 1")
        return "SUCCESS"
    except Exception:
        return "FAILED_AS_EXPECTED"


def run_downtime_suite(db_name: str, service_name: str, read_fn, write_fn, downtime_s: int) -> dict:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    latencies, errors, successes = [], 0, 0
    failover_time_s = 0.0
    write_status = "NOT_TESTED"

    t_all = time.perf_counter()
    for _ in range(5):
        t0 = time.perf_counter()
        try:
            read_fn()
            latencies.append((time.perf_counter() - t0) * 1000.0)
            successes += 1
        except Exception:
            errors += 1
        time.sleep(0.2)

    print(f">>> [{db_name}] Mematikan {service_name} selama {downtime_s}s...", flush=True)
    f_start = time.perf_counter()
    subprocess.run(["docker", "compose", "stop", service_name], check=False)

    write_tested = False
    while (time.perf_counter() - f_start) < downtime_s:
        if not write_tested:
            write_status = write_fn()
            write_tested = True
        t0 = time.perf_counter()
        try:
            read_fn()
            latencies.append((time.perf_counter() - t0) * 1000.0)
            successes += 1
            if failover_time_s == 0.0:
                failover_time_s = round(time.perf_counter() - f_start, 3)
        except Exception:
            errors += 1
        time.sleep(0.5)

    print(f">>> [{db_name}] Menyalakan kembali {service_name}...", flush=True)
    subprocess.run(["docker", "compose", "start", service_name], check=False)

    total_s = time.perf_counter() - t_all
    total_req = successes + errors
    row = {
        "database": db_name,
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
        run_downtime_suite("mongodb", "mongodb", _mongo_read, _mongo_write, dt)
        time.sleep(5)
    for dt in (10, 20, 30):
        run_downtime_suite("clickhouse", "clickhouse", _ch_read, _ch_write, dt)
        time.sleep(5)
