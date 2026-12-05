"""PostgreSQL High Availability & Failover Benchmark (E8).

Semua probe lewat HAProxy:
- 15000 : write / read-write  -> primary
- 15001 : read-only           -> replica (primary backup)
- 15002 : read-any            -> primary + replica

Yang diukur per fase (baseline / during / recovery):
- p50, p95, p99 latency
- jumlah sukses, error, timeout
- backend yang melayani (primary vs replica)

Write probe saat downtime adalah INSERT nyata ke `occurrences` + `occurrence_raw`,
lalu diverifikasi di primary dan replica setelah recovery.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import polars as pl
import psycopg
from dotenv import load_dotenv

try:  # run as module (python -m benchmark.run_ha_postgres)
    from .csv_io import append_rows, new_run_id
except ImportError:  # run as script (python benchmark/run_ha_postgres.py)
    from csv_io import append_rows, new_run_id

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = REPO_ROOT / "benchmark/results/postgres_ha_downtime_metrics.csv"
FIXTURE = REPO_ROOT / "data/processed/batch_1_300k.parquet"

PROBE_ID = 990000000001
PROBE_YEAR = 2025
PROBE_PAYLOAD = {
    "gbifID": PROBE_ID,
    "gbif_id": PROBE_ID,
    "eventDate": "2025-12-05",
    "year": PROBE_YEAR,
    "month": 12,
    "day": 5,
    "decimalLatitude": -7.7956,
    "decimalLongitude": 110.3695,
    "stateProvince": "DI Yogyakarta",
    "basisOfRecord": "HUMAN_OBSERVATION",
    "occurrenceStatus": "PRESENT",
    "probe": "ha_downtime",
}

READ_SQL = """
SELECT o.gbif_id, t.scientific_name, o.event_date,
       o.decimal_latitude, o.decimal_longitude,
       pg_is_in_recovery(), inet_server_addr()::text
FROM occurrences o
JOIN taxa t ON t.taxon_key = o.taxon_key
WHERE o.gbif_id = %s
  AND o.event_year = %s
"""

INSERT_OCCURRENCE_SQL = """
INSERT INTO occurrences (
    gbif_id, taxon_key, dataset_key, event_date, event_year,
    event_month, event_day, decimal_latitude, decimal_longitude,
    state_province, basis_of_record, occurrence_status
) VALUES (
    %s, %s, %s, DATE '2025-12-05', %s, 12, 5,
    -7.7956, 110.3695, 'DI Yogyakarta', 'HUMAN_OBSERVATION', 'PRESENT'
)
ON CONFLICT (gbif_id, event_year) DO NOTHING
"""

INSERT_RAW_SQL = """
INSERT INTO occurrence_raw (
    gbif_id, payload, source_file, source_row, payload_hash
) VALUES (%s, %s::jsonb, 'ha_probe', NULL, %s)
ON CONFLICT (gbif_id) DO NOTHING
"""


# ---------------------------------------------------------------- connections

def _port(name: str, default: str) -> str:
    return os.getenv(name, default)


def get_dsns() -> dict[str, str]:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")

    primary_port = _port("BIOTRACK_POSTGRES_PRIMARY_PORT", "15432")
    replica_port = _port("BIOTRACK_POSTGRES_REPLICA_PORT", "15433")
    rw_port = _port("BIOTRACK_HAPROXY_RW_PORT", "15000")
    ro_port = _port("BIOTRACK_HAPROXY_RO_PORT", "15001")
    any_port = _port("BIOTRACK_HAPROXY_READANY_PORT", "15002")

    base = f"{user}:{password}@{host}"
    return {
        "rw": f"postgresql://{base}:{rw_port}/{db}",
        "ro": f"postgresql://{base}:{ro_port}/{db}",
        "any": f"postgresql://{base}:{any_port}/{db}",
        "primary": f"postgresql://{base}:{primary_port}/{db}",
        "replica": f"postgresql://{base}:{replica_port}/{db}",
    }


def _connect(dsn: str, timeout_s: float = 2.0):
    return psycopg.connect(
        dsn,
        connect_timeout=max(1, int(round(timeout_s))),
        options=f"-c statement_timeout={int(timeout_s * 1000)}",
    )


# --------------------------------------------------------------------- sample

def load_pairs(n: int) -> list[tuple[int, int]]:
    if FIXTURE.exists():
        df = pl.read_parquet(FIXTURE, columns=["gbif_id", "event_year"])
        if df.height > n:
            df = df.sample(n=n, seed=42)
        return [(int(r[0]), int(r[1])) for r in df.iter_rows()]

    dsns = get_dsns()
    with _connect(dsns["primary"], 5.0) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT gbif_id, event_year FROM occurrences ORDER BY random() LIMIT %s",
            (n,),
        )
        return [(int(r[0]), int(r[1])) for r in cur.fetchall()]


def _probe_keys(dsn: str, pair: tuple[int, int]) -> tuple[str, str]:
    with _connect(dsn, 5.0) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT taxon_key, dataset_key FROM occurrences WHERE gbif_id = %s AND event_year = %s",
            pair,
        )
        row = cur.fetchone()
        if row:
            return str(row[0]), str(row[1])

        cur.execute("SELECT taxon_key FROM taxa LIMIT 1")
        taxon_key = str(cur.fetchone()[0])
        cur.execute("SELECT dataset_key FROM datasets LIMIT 1")
        dataset_key = str(cur.fetchone()[0])
        return taxon_key, dataset_key


# ------------------------------------------------------------------ read probe

def _percentiles(values: list[float]) -> tuple[float | None, float | None, float | None]:
    if not values:
        return None, None, None
    p50, p95, p99 = np.percentile(values, [50, 95, 99], method="linear")
    return round(float(p50), 3), round(float(p95), 3), round(float(p99), 3)


def run_reads(
    dsn: str,
    pairs: list[tuple[int, int]],
    target_n: int,
    timeout_s: float,
    deadline: float | None = None,
    ref_start: float | None = None,
) -> dict:
    latencies: list[float] = []
    errors = 0
    timeouts = 0
    backend_primary = 0
    backend_replica = 0
    first_success_s: float | None = None
    error_types: dict[str, int] = {}

    i = 0
    while len(latencies) + errors < target_n:
        if deadline is not None and time.perf_counter() >= deadline:
            break

        pair = pairs[i % len(pairs)]
        i += 1
        t0 = time.perf_counter()
        try:
            with _connect(dsn, timeout_s) as conn, conn.cursor() as cur:
                cur.execute(READ_SQL, pair)
                row = cur.fetchone()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if row is None:
                raise RuntimeError("lookup returned 0 rows")

            latencies.append(elapsed_ms)
            if bool(row[5]):
                backend_replica += 1
            else:
                backend_primary += 1

            if first_success_s is None and ref_start is not None:
                first_success_s = round(time.perf_counter() - ref_start, 3)
        except Exception as exc:  # noqa: BLE001 - benchmark harus mencatat semua error
            errors += 1
            name = type(exc).__name__
            error_types[name] = error_types.get(name, 0) + 1
            message = str(exc).lower()
            if "timeout" in message or "timed out" in message:
                timeouts += 1
            if deadline is not None and time.perf_counter() >= deadline:
                break
            time.sleep(0.02)

    p50, p95, p99 = _percentiles(latencies)
    note = ""
    if error_types:
        note = ";".join(f"{k}={v}" for k, v in sorted(error_types.items()))

    return {
        "n": len(latencies) + errors,
        "success": len(latencies),
        "error": errors,
        "timeout": timeouts,
        "p50_ms": p50,
        "p95_ms": p95,
        "p99_ms": p99,
        "backend_primary": backend_primary,
        "backend_replica": backend_replica,
        "failover_s": first_success_s,
        "note": note,
    }


# ----------------------------------------------------------------- write probe

def _payload_body() -> tuple[str, str]:
    body = json.dumps(PROBE_PAYLOAD, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return body, digest


def clean_probe(dsn: str) -> None:
    with _connect(dsn, 5.0) as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM occurrences WHERE gbif_id = %s AND event_year = %s",
            (PROBE_ID, PROBE_YEAR),
        )
        cur.execute("DELETE FROM occurrence_raw WHERE gbif_id = %s", (PROBE_ID,))
        conn.commit()


def write_probe(dsn: str, taxon_key: str, dataset_key: str, timeout_s: float = 2.0) -> dict:
    body, digest = _payload_body()
    t0 = time.perf_counter()
    try:
        with _connect(dsn, timeout_s) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    INSERT_OCCURRENCE_SQL,
                    (PROBE_ID, taxon_key, dataset_key, PROBE_YEAR),
                )
                cur.execute(INSERT_RAW_SQL, (PROBE_ID, body, digest))
            conn.commit()
        return {
            "status": "SUCCESS",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "error": "",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "FAILED_AS_EXPECTED",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "error": f"{type(exc).__name__}: {exc}",
        }


def _row_visible(dsn: str) -> bool:
    try:
        with _connect(dsn, 2.0) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM occurrences WHERE gbif_id = %s AND event_year = %s",
                (PROBE_ID, PROBE_YEAR),
            )
            return cur.fetchone() is not None
    except Exception:  # noqa: BLE001
        return False


def wait_visible(dsn: str, timeout_s: float = 15.0) -> tuple[bool, float]:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        if _row_visible(dsn):
            return True, round(time.perf_counter() - t0, 3)
        time.sleep(0.25)
    return False, round(time.perf_counter() - t0, 3)


# ---------------------------------------------------------------------- docker

def compose(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def wait_service(dsn: str, expect_recovery: bool, timeout_s: float = 60.0) -> tuple[bool, float]:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        try:
            with _connect(dsn, 2.0) as conn, conn.cursor() as cur:
                cur.execute("SELECT pg_is_in_recovery()")
                if bool(cur.fetchone()[0]) == expect_recovery:
                    return True, round(time.perf_counter() - t0, 3)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False, round(time.perf_counter() - t0, 3)


def wait_replication(dsns: dict[str, str], timeout_s: float = 60.0) -> tuple[bool, float]:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        try:
            with _connect(dsns["primary"], 2.0) as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'"
                )
                if int(cur.fetchone()[0]) > 0:
                    return True, round(time.perf_counter() - t0, 3)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False, round(time.perf_counter() - t0, 3)


def retry_write(
    dsn: str, taxon_key: str, dataset_key: str, timeout_s: float, attempts: int = 10
) -> dict:
    last: dict = {}
    for attempt in range(attempts):
        last = write_probe(dsn, taxon_key, dataset_key, timeout_s)
        if last["status"] == "SUCCESS":
            return last
        time.sleep(0.5)
    return last


# -------------------------------------------------------------------- scenario

LISTENERS = {
    "rw": "rw",
    "ro": "ro",
    "any": "any",
}


def _row(
    run_id: str,
    scenario: str,
    downtime_s: int,
    listener: str,
    phase: str,
    stats: dict,
    **extra,
) -> dict:
    row = {
        "run_id": run_id,
        "scenario": scenario,
        "downtime_s": downtime_s,
        "listener": listener,
        "phase": phase,
        "n": stats.get("n", 0),
        "success": stats.get("success", 0),
        "error": stats.get("error", 0),
        "timeout": stats.get("timeout", 0),
        "p50_ms": stats.get("p50_ms"),
        "p95_ms": stats.get("p95_ms"),
        "p99_ms": stats.get("p99_ms"),
        "backend_primary": stats.get("backend_primary", 0),
        "backend_replica": stats.get("backend_replica", 0),
        "failover_s": stats.get("failover_s"),
        "write_status": stats.get("write_status", ""),
        "write_latency_ms": stats.get("write_latency_ms"),
        "verified_primary": stats.get("verified_primary", ""),
        "verified_replica": stats.get("verified_replica", ""),
        "recovery_wait_s": stats.get("recovery_wait_s"),
        "replication_wait_s": stats.get("replication_wait_s"),
        "note": stats.get("note", ""),
    }
    row.update(extra)
    return row


def run_scenario(
    scenario: str,
    downtime_s: int,
    samples: int,
    warmup: int,
    timeout_s: float,
    pairs: list[tuple[int, int]],
    keep_probe: bool,
    run_id: str,
) -> list[dict]:
    dsns = get_dsns()
    service = {"primary_down": "pg-primary", "replica_down": "pg-replica"}.get(scenario)
    rows: list[dict] = []

    print(f"\n=== {scenario} downtime={downtime_s}s samples={samples} ===", flush=True)

    # Bersihkan probe dari run sebelumnya.
    try:
        clean_probe(dsns["primary"])
    except Exception as exc:  # noqa: BLE001
        print(f"  ! gagal membersihkan probe: {exc}", flush=True)

    # Warm-up: tidak dicatat.
    for name in ("rw", "ro", "any"):
        run_reads(dsns[name], pairs, warmup, timeout_s)
    print(f"  warm-up {warmup} request/listener selesai", flush=True)

    # Fase baseline.
    for name in ("rw", "ro", "any"):
        stats = run_reads(dsns[name], pairs, samples, timeout_s)
        rows.append(_row(run_id, scenario, downtime_s, name, "baseline", stats))
        print(
            f"  baseline {name}: n={stats['n']} ok={stats['success']} "
            f"err={stats['error']} p50={stats['p50_ms']} p95={stats['p95_ms']} p99={stats['p99_ms']}",
            flush=True,
        )

    if service is None or downtime_s <= 0:
        return rows

    taxon_key, dataset_key = _probe_keys(dsns["primary"], pairs[0])

    print(f"  >>> stop {service}", flush=True)
    result = compose("stop", service)
    if result.returncode != 0:
        print(f"  ! stop gagal: {result.stderr.strip()}", flush=True)
    down_start = time.perf_counter()

    # Fase during: write probe + baca semua listener berjalan bersamaan
    # supaya ketiganya mendapat jendela downtime yang sama.
    deadline = down_start + downtime_s
    during_names = ("rw", "ro", "any")
    with ThreadPoolExecutor(max_workers=len(during_names) + 1) as pool:
        write_future = pool.submit(
            write_probe, dsns["rw"], taxon_key, dataset_key, timeout_s
        )
        read_futures = {
            name: pool.submit(
                run_reads,
                dsns[name],
                pairs,
                max(samples, 5000),
                timeout_s,
                deadline,
                down_start,
            )
            for name in during_names
        }
        write_during = write_future.result()
        during_stats = {name: future.result() for name, future in read_futures.items()}

    print(f"  write during: {write_during['status']} ({write_during['error']})", flush=True)
    for name in during_names:
        stats = dict(during_stats[name])
        if name == "rw":
            # Write probe dijalankan pada jalur yang sama (15000), jadi statusnya
            # ditempelkan ke baris during rw agar tidak ada baris terpisah.
            stats["write_status"] = write_during["status"]
            stats["write_latency_ms"] = write_during["latency_ms"]
            stats["note"] = ";".join(
                part for part in (stats.get("note", ""), write_during["error"]) if part
            )
        rows.append(_row(run_id, scenario, downtime_s, name, "during", stats))
        print(
            f"  during {name}: n={stats['n']} ok={stats['success']} "
            f"err={stats['error']} p50={stats['p50_ms']} p95={stats['p95_ms']} "
            f"p99={stats['p99_ms']} failover={stats['failover_s']}s",
            flush=True,
        )

    print(f"  >>> start {service}", flush=True)
    compose("start", service)
    expect_recovery = service == "pg-replica"
    ready, ready_s = wait_service(
        dsns["replica"] if expect_recovery else dsns["primary"],
        expect_recovery=expect_recovery,
    )
    replication_ok, replication_s = wait_replication(dsns)
    print(
        f"  recovery: ready={ready} ({ready_s}s) replication={replication_ok} ({replication_s}s)",
        flush=True,
    )

    # Fase recovery.
    for name in ("rw", "ro", "any"):
        stats = run_reads(dsns[name], pairs, samples, timeout_s)
        stats["recovery_wait_s"] = ready_s
        stats["replication_wait_s"] = replication_s
        rows.append(_row(run_id, scenario, downtime_s, name, "recovery", stats))
        print(
            f"  recovery {name}: n={stats['n']} ok={stats['success']} "
            f"err={stats['error']} p50={stats['p50_ms']} p95={stats['p95_ms']} p99={stats['p99_ms']}",
            flush=True,
        )

    # Retry write lewat HAProxy write path, lalu verifikasi langsung.
    write_recovery = retry_write(dsns["rw"], taxon_key, dataset_key, timeout_s)
    verified_primary = _row_visible(dsns["primary"])
    verified_replica, replica_wait_s = wait_visible(dsns["replica"])
    write_row = {
        "n": 1,
        "success": 1 if write_recovery["status"] == "SUCCESS" else 0,
        "error": 0 if write_recovery["status"] == "SUCCESS" else 1,
        "timeout": 0,
        "p50_ms": write_recovery["latency_ms"],
        "p95_ms": write_recovery["latency_ms"],
        "p99_ms": write_recovery["latency_ms"],
        "backend_primary": 1 if write_recovery["status"] == "SUCCESS" else 0,
        "backend_replica": 0,
        "write_status": write_recovery["status"],
        "write_latency_ms": write_recovery["latency_ms"],
        "verified_primary": verified_primary,
        "verified_replica": verified_replica,
        "recovery_wait_s": ready_s,
        "replication_wait_s": replication_s,
        "note": write_recovery["error"] or f"replica_visible_after={replica_wait_s}s",
    }
    rows.append(_row(run_id, scenario, downtime_s, "rw", "recovery_write", write_row))
    print(
        f"  write recovery: {write_recovery['status']} "
        f"verified_primary={verified_primary} verified_replica={verified_replica}",
        flush=True,
    )

    # Jangan biarkan baris probe mengotori data.
    if not keep_probe:
        try:
            clean_probe(dsns["primary"])
            print("  probe dibersihkan", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"  ! gagal membersihkan probe: {exc}", flush=True)

    return rows


# ------------------------------------------------------------------------ main

def main() -> None:
    parser = argparse.ArgumentParser(description="PostgreSQL HA benchmark via HAProxy")
    parser.add_argument(
        "--scenario",
        choices=["baseline", "primary_down", "replica_down", "all"],
        default="all",
    )
    parser.add_argument("--downtime", type=int, nargs="+", default=[10, 20, 30])
    parser.add_argument("--samples", type=int, default=1000, help="sampel per fase")
    parser.add_argument("--warmup", type=int, default=50)
    parser.add_argument("--timeout", type=float, default=2.0, help="detik")
    parser.add_argument("--keep-probe", action="store_true")
    parser.add_argument("--output", type=Path, default=OUT_CSV)
    args = parser.parse_args()

    pairs = load_pairs(max(args.samples, 1000))
    if not pairs:
        raise SystemExit("Tidak ada sampel (gbif_id, event_year)")

    run_id = new_run_id("pg_ha")
    all_rows: list[dict] = []

    if args.scenario in ("baseline", "all"):
        all_rows.extend(
            run_scenario(
                "baseline",
                0,
                args.samples,
                args.warmup,
                args.timeout,
                pairs,
                args.keep_probe,
                run_id,
            )
        )

    if args.scenario in ("primary_down", "all", "replica_down"):
        scenarios = (
            ["primary_down", "replica_down"]
            if args.scenario == "all"
            else [args.scenario]
        )
        for downtime in args.downtime:
            for scenario in scenarios:
                all_rows.extend(
                    run_scenario(
                        scenario,
                        downtime,
                        args.samples,
                        args.warmup,
                        args.timeout,
                        pairs,
                        args.keep_probe,
                        run_id,
                    )
                )
                time.sleep(5)

    if all_rows:
        append_rows(args.output, all_rows)
        print(f"\nTersimpan: {args.output} ({len(all_rows)} baris)", flush=True)


if __name__ == "__main__":
    main()
