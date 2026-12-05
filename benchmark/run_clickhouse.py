"""ClickHouse Replicated Cluster Benchmark Runner (E1, E2, E3, E4, E7).

Executes:
- Round 1 (Incremental Append): 300K (batch_1) -> E2,E3,E4,E7 -> +batch_2 (600K) -> E2,E3,E4,E7 -> +batch_3 (900K) -> E2,E3,E4,E7
- Round 2 (Initial Bulk Load from empty): 600K (batch_1+2) -> E1, and 900K (batch_1+2+3) -> E1

Outputs results to: benchmark/results/clickhouse_metrics.csv
"""

import csv
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import clickhouse_connect
import numpy as np
from dotenv import load_dotenv

try:
    from .csv_io import new_run_id
except ImportError:
    from csv_io import new_run_id

# Allow importing load_batch from etl/
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from etl.load_clickhouse import load_batch  # noqa: E402

load_dotenv()

OUT_CSV = Path("benchmark/results/clickhouse_metrics.csv")
BATCHES = [
    Path("data/processed/batch_1_300k.parquet"),
    Path("data/processed/batch_2_300k.parquet"),
    Path("data/processed/batch_3_300k.parquet"),
]


def get_client(port_env: str = "BIOTRACK_CLICKHOUSE_HTTP_PORT", default_port: str = "18123"):
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(os.getenv(port_env, default_port)),
        username=os.getenv("CLICKHOUSE_USER", "biotrack"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
        database=os.getenv("CLICKHOUSE_DB", "biotrack"),
    )


def get_docker_stats(container_pattern: str = "clickhouse-1") -> dict:
    try:
        out = subprocess.check_output(
            [
                "docker", "stats", "--no-stream", "--format",
                "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.BlockIO}}",
            ],
            text=True,
        )
        for line in out.strip().splitlines():
            if container_pattern in line and "keeper" not in line:
                _, cpu, mem, blk = line.split("|")
                ram_used = mem.split("/")[0].strip()
                return {"cpu": cpu.strip(), "ram": ram_used, "disk_io": blk.strip()}
    except Exception as e:
        print(f"Warning docker stats: {e}")
    return {"cpu": "-", "ram": "-", "disk_io": "-"}


def get_disk_mb(client) -> tuple[float, float, int]:
    row = client.query(
        """
        SELECT
            round(sum(bytes_on_disk) / 1048576, 2) AS disk_mb,
            round(sum(data_uncompressed_bytes) / 1048576, 2) AS uncompressed_mb,
            sum(rows) AS total_rows
        FROM system.parts
        WHERE database = currentDatabase()
          AND table = 'fact_occurrences'
          AND active = 1
        """
    ).first_row
    return float(row[0] or 0.0), float(row[1] or 0.0), int(row[2] or 0)


def truncate_cluster(client) -> None:
    client.command("TRUNCATE TABLE IF EXISTS fact_occurrences ON CLUSTER gbif SYNC")
    time.sleep(1.0)


def bench_query(client, sql: str, params_list: list[dict]) -> dict:
    # Warm-up 1 call
    client.query(sql, parameters=params_list[0])
    latencies = []
    last_count = 0
    t_start = time.perf_counter()
    for params in params_list:
        t0 = time.perf_counter()
        res = client.query(sql, parameters=params)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        last_count = len(res.result_rows)
    total_s = time.perf_counter() - t_start
    return {
        "read_throughput_req_s": round(len(params_list) / total_s, 2),
        "latency_avg_ms": round(float(np.mean(latencies)), 3),
        "latency_p95_ms": round(float(np.percentile(latencies, 95)), 3),
        "correctness_rows": last_count,
    }


def run_read_suite(client, scale_label: str, suffix: str) -> list[dict]:
    rows_out = []

    # Sample 100 gbif_ids for E2
    sample_ids = [r[0] for r in client.query("SELECT gbif_id FROM fact_occurrences LIMIT 1000").result_rows]
    random.seed(42)
    random.shuffle(sample_ids)
    e2_params = [{"gid": gid} for gid in sample_ids[:100]]

    e2 = bench_query(
        client,
        """
        SELECT gbif_id, scientific_name, event_date, decimal_latitude, decimal_longitude
        FROM fact_occurrences FINAL
        WHERE gbif_id = {gid:Int64}
        LIMIT 1
        """,
        e2_params,
    )
    rows_out.append({"kode": f"E2.{suffix}", "skenario": "Point Lookup", "skala": scale_label, **e2})

    # E3: Filter Taksonomi & Rentang Waktu (matching PostgreSQL & MongoDB queries)
    e3_queries = [
        (
            "Animalia_Passer_2023_2025",
            """
            SELECT gbif_id, species, state_province, event_date
            FROM fact_occurrences
            WHERE kingdom = 'Animalia' AND genus = 'Passer' AND event_year BETWEEN 2023 AND 2025
            """,
        ),
        (
            "Animalia_Spilopelia_2020_2025",
            """
            SELECT gbif_id, species, state_province, event_date
            FROM fact_occurrences
            WHERE kingdom = 'Animalia' AND genus = 'Spilopelia' AND event_year BETWEEN 2020 AND 2025
            """,
        ),
        (
            "Plantae_2023_2025",
            """
            SELECT gbif_id, species, state_province, event_date
            FROM fact_occurrences
            WHERE kingdom = 'Plantae' AND event_year BETWEEN 2023 AND 2025
            """,
        ),
    ]
    for qname, qsql in e3_queries:
        res = bench_query(client, qsql, [{}] * 15)
        rows_out.append({
            "kode": f"E3.{suffix}",
            "skenario": f"Filter Taksonomi ({qname})",
            "skala": scale_label,
            **res,
        })

    # E4: Agregasi Analitik (matching MongoDB & PostgreSQL)
    e4_queries = [
        (
            "obs_per_year",
            """
            SELECT event_year, count() AS total
            FROM fact_occurrences
            GROUP BY event_year
            ORDER BY event_year
            """,
        ),
        (
            "obs_per_taxonomy_top20",
            """
            SELECT kingdom, family, count() AS total
            FROM fact_occurrences
            GROUP BY kingdom, family
            ORDER BY total DESC
            LIMIT 20
            """,
        ),
        (
            "obs_per_province",
            """
            SELECT state_province, count() AS total
            FROM fact_occurrences
            GROUP BY state_province
            ORDER BY total DESC
            """,
        ),
    ]
    for qname, qsql in e4_queries:
        res = bench_query(client, qsql, [{}] * 15)
        rows_out.append({
            "kode": f"E4.{suffix}",
            "skenario": f"Agregasi Analitik ({qname})",
            "skala": scale_label,
            **res,
        })

    # E7: Resource Usage + Replication Check
    disk_mb, uncompressed_mb, active_rows = get_disk_mb(client)
    stats = get_docker_stats("clickhouse-1")
    rows_out.append({
        "kode": f"E7.{suffix}",
        "skenario": "Resource Usage",
        "skala": scale_label,
        "correctness_rows": active_rows,
        "disk_mb": disk_mb,
        "uncompressed_mb": uncompressed_mb,
        "ram": stats["ram"],
        "cpu": stats["cpu"],
        "disk_io": stats["disk_io"],
    })
    return rows_out


def main() -> None:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    client = get_client()
    all_rows = []
    run_id = new_run_id("ch")

    # ==========================================================
    # ROUND 1: Incremental Append (300K -> 600K -> 900K)
    # ==========================================================
    print("=== ROUND 1: Reset & Incremental Append (300K -> 600K -> 900K) ===")
    truncate_cluster(client)

    scales = [("300K", "1", 300_000), ("600K", "2", 600_000), ("900K", "3", 900_000)]
    for idx, (scale_label, suffix, expected_total) in enumerate(scales):
        mode = "Initial Bulk Load" if idx == 0 else "Incremental Append"
        t0 = time.perf_counter()
        load_batch(BATCHES[idx])
        elapsed = round(time.perf_counter() - t0, 3)

        time.sleep(1.5)
        disk_mb, uncompressed_mb, active_rows = get_disk_mb(client)
        stats = get_docker_stats("clickhouse-1")

        all_rows.append({
            "kode": f"E1.{suffix}",
            "skenario": f"E1 ({mode})",
            "skala": scale_label,
            "total_waktu_s": elapsed,
            "write_throughput_rec_s": round(300_000 / elapsed, 2),
            "correctness_rows": active_rows,
            "disk_mb": disk_mb,
            "uncompressed_mb": uncompressed_mb,
            "ram": stats["ram"],
            "cpu": stats["cpu"],
            "disk_io": stats["disk_io"],
        })

        all_rows.extend(run_read_suite(client, scale_label, suffix))

    # Verify replica count on clickhouse-2
    try:
        c2 = get_client("BIOTRACK_CLICKHOUSE_HTTP_PORT_2", "18124")
        c2_count = c2.query("SELECT count() FROM fact_occurrences").first_row[0]
        print(f"[Replication Check] clickhouse-2 row count: {c2_count:,}")
    except Exception as e:
        print(f"[Replication Check] Warning: {e}")

    # ==========================================================
    # ROUND 2: Initial Bulk Load from empty (600K & 900K)
    # ==========================================================
    print("\n=== ROUND 2: Initial Bulk Load from empty (600K & 900K) ===")
    for num_batches, scale_label, suffix in [(2, "600K", "2"), (3, "900K", "3")]:
        truncate_cluster(client)
        t0 = time.perf_counter()
        for b_idx in range(num_batches):
            load_batch(BATCHES[b_idx])
        elapsed = round(time.perf_counter() - t0, 3)

        time.sleep(1.5)
        disk_mb, uncompressed_mb, active_rows = get_disk_mb(client)
        stats = get_docker_stats("clickhouse-1")
        total_loaded = num_batches * 300_000
        all_rows.append({
            "kode": f"E1.{suffix}_clean",
            "skenario": "E1 (Initial Bulk Load from 0)",
            "skala": scale_label,
            "total_waktu_s": elapsed,
            "write_throughput_rec_s": round(total_loaded / elapsed, 2),
            "correctness_rows": active_rows,
            "disk_mb": disk_mb,
            "uncompressed_mb": uncompressed_mb,
            "ram": stats["ram"],
            "cpu": stats["cpu"],
            "disk_io": stats["disk_io"],
        })

    for row in all_rows:
        row["run_id"] = run_id

    fieldnames = [
        "run_id", "kode", "skenario", "skala", "total_waktu_s", "write_throughput_rec_s",
        "read_throughput_req_s", "latency_avg_ms", "latency_p50_ms", "latency_p95_ms",
        "latency_p99_ms", "correctness_rows", "disk_mb", "uncompressed_mb", "ram", "cpu", "disk_io",
    ]
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in all_rows:
            writer.writerow(r)

    print(f"\nSemua hasil benchmark ClickHouse tersimpan di: {OUT_CSV}")


if __name__ == "__main__":
    main()
