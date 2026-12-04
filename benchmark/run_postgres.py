"""PostgreSQL + PostGIS Benchmark Runner (E2, E3, E4, E5, E7).

Outputs metrics matching the project's experiment matrix to:
benchmark/results/postgres_metrics.csv
"""

import csv
import os
import random
import subprocess
import time
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv

load_dotenv()

OUT_CSV = Path("benchmark/results/postgres_metrics.csv")


def get_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", os.getenv("POSTGRES_PORT", "15432"))
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def get_docker_stats(container_pattern: str = "pg-primary") -> dict:
    try:
        out = subprocess.check_output(
            [
                "docker", "stats", "--no-stream", "--format",
                "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.BlockIO}}"
            ],
            text=True,
        )
        for line in out.strip().splitlines():
            if container_pattern in line:
                name, cpu, mem, blk = line.split("|")
                ram_used = mem.split("/")[0].strip()
                return {"cpu": cpu.strip(), "ram": ram_used, "disk_io": blk.strip()}
    except Exception as e:
        print(f"Warning docker stats: {e}")
    return {"cpu": "-", "ram": "-", "disk_io": "-"}


def bench_query(cur, sql: str, params_list: list) -> dict:
    latencies = []
    last_count = 0
    t_start = time.perf_counter()
    for params in params_list:
        t0 = time.perf_counter()
        cur.execute(sql, params)
        rows = cur.fetchall()
        latencies.append((time.perf_counter() - t0) * 1000.0)
        last_count = len(rows)
    total_s = time.perf_counter() - t_start
    return {
        "read_throughput": round(len(params_list) / total_s, 2),
        "latency_avg_ms": round(float(np.mean(latencies)), 3),
        "latency_p50_ms": round(float(np.percentile(latencies, 50)), 3),
        "latency_p95_ms": round(float(np.percentile(latencies, 95)), 3),
        "latency_p99_ms": round(float(np.percentile(latencies, 99)), 3),
        "correctness": last_count,
    }


def main(scale_label: str = "900K", suffix: str = "3") -> None:
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    results = []

    with psycopg.connect(get_dsn()) as conn:
        with conn.cursor() as cur:
            # Ambil 100 sampel gbif_id acak untuk E2
            cur.execute("SELECT gbif_id FROM occurrences LIMIT 1000")
            sample_ids = [r[0] for r in cur.fetchall()]
            random.shuffle(sample_ids)
            e2_params = [(gid,) for gid in sample_ids[:100]]

            # E2: Point Lookup
            e2 = bench_query(
                cur,
                """
                SELECT o.gbif_id, t.scientific_name, o.event_date, o.decimal_latitude, o.decimal_longitude
                FROM occurrences o
                JOIN taxa t ON o.taxon_key = t.taxon_key
                WHERE o.gbif_id = %s
                """,
                e2_params,
            )
            results.append({"kode": f"E2.{suffix}", "skenario": "Point Lookup", "skala": scale_label, **e2})

            # E3: Filter Taksonomi & Waktu
            e3 = bench_query(
                cur,
                """
                SELECT o.gbif_id, t.species, o.state_province, o.event_date
                FROM occurrences o
                JOIN taxa t ON o.taxon_key = t.taxon_key
                WHERE t.kingdom = %s AND o.event_year = %s
                LIMIT 1000
                """,
                [("Animalia", 2024)] * 20,
            )
            results.append({"kode": f"E3.{suffix}", "skenario": "Filter Taksonomi & Waktu", "skala": scale_label, **e3})

            # E4: Agregasi Analitik
            e4 = bench_query(
                cur,
                """
                SELECT o.event_year, t.kingdom, COUNT(*) AS total
                FROM occurrences o
                JOIN taxa t ON o.taxon_key = t.taxon_key
                GROUP BY o.event_year, t.kingdom
                ORDER BY o.event_year, total DESC
                """,
                [()] * 10,
            )
            results.append({"kode": f"E4.{suffix}", "skenario": "Agregasi Analitik", "skala": scale_label, **e4})

            # E5: Spatial Filter (Radius 50 km dari Yogyakarta)
            e5 = bench_query(
                cur,
                """
                SELECT o.gbif_id, o.decimal_latitude, o.decimal_longitude
                FROM occurrences o
                WHERE ST_DWithin(
                    o.geom::geography,
                    ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography,
                    %s
                )
                LIMIT 1000
                """,
                [(110.3695, -7.7956, 50000)] * 20,
            )
            results.append({"kode": f"E5.{suffix}", "skenario": "Spatial Filter", "skala": scale_label, **e5})

            # E7: Resource Usage (Disk DB + Docker Stats)
            cur.execute("SELECT pg_size_pretty(pg_database_size(current_database()))")
            disk_size = cur.fetchone()[0]
            stats = get_docker_stats("pg-primary")
            results.append({
                "kode": f"E7.{suffix}",
                "skenario": "Resource Usage",
                "skala": scale_label,
                "disk": disk_size,
                "ram": stats["ram"],
                "cpu": stats["cpu"],
                "disk_io": stats["disk_io"],
            })

    fieldnames = [
        "kode", "skenario", "skala", "read_throughput",
        "latency_avg_ms", "latency_p50_ms", "latency_p95_ms", "latency_p99_ms",
        "correctness", "disk", "ram", "cpu", "disk_io",
    ]
    write_header = not OUT_CSV.exists()
    with open(OUT_CSV, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if write_header:
            writer.writeheader()
        for row in results:
            writer.writerow(row)

    print(f"\nHasil benchmark PostgreSQL ({scale_label}) tersimpan ke {OUT_CSV}:")
    for r in results:
        print(r)


if __name__ == "__main__":
    main()
