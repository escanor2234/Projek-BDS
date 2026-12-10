"""E8 MongoDB and ClickHouse: single-node outage on the local Compose stack."""

import argparse
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import clickhouse_connect
import numpy as np
from dotenv import load_dotenv

from benchmark.csv_io import append_rows, new_run_id
from benchmark.ha_mongo import MongoProbe

ROOT = Path(__file__).resolve().parents[1]
OUT_CSV = ROOT / "benchmark/results/ha_downtime_mongo_ch.csv"
load_dotenv(ROOT / ".env")


class ClickHouseProbe:
    nodes = ("clickhouse", "clickhouse-2")

    def __init__(self):
        self.table = f"e8_probe_{uuid4().hex}"
        self.clients = {}
        self.route = threading.local()

    def client(self, node):
        if node not in self.clients:
            port = ("BIOTRACK_CLICKHOUSE_HTTP_PORT", "18123") if node == self.nodes[0] else (
                "BIOTRACK_CLICKHOUSE_HTTP_PORT_2", "18124"
            )
            self.clients[node] = clickhouse_connect.get_client(
                host="127.0.0.1", port=int(os.getenv(*port)),
                username=os.getenv("CLICKHOUSE_USER", "biotrack"),
                password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
                database=os.getenv("CLICKHOUSE_DB", "biotrack"),
                connect_timeout=1, send_receive_timeout=2, query_retries=0,
                autogenerate_session_id=False,
            )
        return self.clients[node]

    def __enter__(self):
        for node in self.nodes:
            self.client(node)
        try:
            self.client(self.nodes[0]).command(
                f"CREATE TABLE {self.table} ON CLUSTER gbif (id String) "
                f"ENGINE = ReplicatedMergeTree('/clickhouse/tables/{{shard}}/{{database}}/{self.table}', "
                "'{replica}') ORDER BY id",
                settings={"distributed_ddl_task_timeout": 10},
            )
            self.write("seed")
            wait_for(lambda: self.verified("seed", None))
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        try:
            self.client(self.nodes[0]).command(
                f"DROP TABLE IF EXISTS {self.table} ON CLUSTER gbif SYNC",
                settings={"distributed_ddl_task_timeout": 10},
            )
        finally:
            for client in self.clients.values():
                client.close()

    def target(self, scenario):
        return self.nodes[0 if scenario == "node1_down" else 1]

    def visible(self, node, probe_id):
        return self.client(node).query(
            f"SELECT count() FROM {self.table} WHERE id = {{probe_id:String}}",
            parameters={"probe_id": probe_id},
        ).first_row[0] > 0

    def on_available_node(self, operation):
        preferred = getattr(self.route, "preferred", self.nodes[0])
        for node in (preferred, *(node for node in self.nodes if node != preferred)):
            try:
                result = operation(node)
                self.route.preferred = node
                return result
            except Exception as error:
                last_error = error
        raise last_error

    def read(self):
        if not self.on_available_node(lambda node: self.visible(node, "seed")):
            raise RuntimeError("Missing read probe")

    def write(self, probe_id):
        self.on_available_node(lambda node: self.client(node).insert(
            self.table, [[probe_id]], column_names=["id"], settings={"insert_quorum": 0},
        ))

    def verified(self, probe_id, stopped_service):
        return all(self.visible(node, probe_id) for node in self.nodes)

    def ready(self):
        return all(self.client(node).query(
            "SELECT active_replicas = 2 AND is_readonly = 0 FROM system.replicas "
            "WHERE database = currentDatabase() AND table = {table:String}",
            parameters={"table": self.table},
        ).first_row[0] for node in self.nodes)


def wait_for(check, timeout=90):
    start = time.perf_counter()
    deadline = start + timeout
    while time.perf_counter() < deadline:
        try:
            if check():
                return round(time.perf_counter() - start, 3)
        except Exception:
            pass
        time.sleep(0.25)
    raise TimeoutError("Replica readiness or probe verification timed out")


def compose(action, service, *options):
    subprocess.run(["docker", "compose", action, *options, service], cwd=ROOT, check=True, timeout=40)


def sample_reads(probe, start, deadline=None, samples=None):
    latencies = []
    errors = 0
    first = None
    while ((samples is None or len(latencies) + errors < samples)
           and (deadline is None or time.perf_counter() < deadline)):
        t0 = time.perf_counter()
        try:
            probe.read()
            elapsed = time.perf_counter()
            if deadline is not None and elapsed >= deadline:
                errors += 1
                break
            latencies.append((elapsed - t0) * 1000)
            if first is None:
                first = round(elapsed - start, 3)
        except Exception:
            errors += 1
        if deadline is not None:
            time.sleep(min(0.05, max(0, deadline - time.perf_counter())))
    p50, p95, p99 = np.percentile(latencies, (50, 95, 99), method="linear") if latencies else (None,) * 3
    return dict(n=len(latencies) + errors, success=len(latencies), error=errors,
                p50_ms=p50, p95_ms=p95, p99_ms=p99, first_read_s=first)


def sample_writes(probe, probe_id, start, deadline):
    first = None
    attempt = 0
    while time.perf_counter() < deadline:
        attempt += 1
        write_id = f"{probe_id}_{attempt}"
        try:
            probe.write(write_id)
            elapsed = time.perf_counter()
            if elapsed < deadline:
                return first or "SUCCESS", round(elapsed - start, 3), write_id
            return first or "WINDOW_EXPIRED", None, None
        except Exception:
            first = first or "FAILED"
            time.sleep(min(0.25, max(0, deadline - time.perf_counter())))
    return first or "NOT_TESTED", None, None


def run_scenario(probe, database, scenario, downtime_s, samples, run_id):
    wait_for(probe.ready)
    target = probe.target(scenario)
    meta = dict(run_id=run_id, database=database, scenario=scenario, target=target, downtime_s=downtime_s)
    print(f"{run_id} {database}: {scenario} ({target}), {downtime_s}s", flush=True)
    baseline = sample_reads(probe, time.perf_counter(), samples=samples)
    if baseline["error"]:
        raise RuntimeError(f"{database} baseline is not healthy; no node stopped")
    probe_id = uuid4().hex
    stop_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            compose("stop", target, "--timeout", "2")
            start = time.perf_counter()
            deadline = start + downtime_s
            reads = pool.submit(sample_reads, probe, start, deadline)
            writes = pool.submit(sample_writes, probe, probe_id, start, deadline)
            time.sleep(max(0, deadline - time.perf_counter()))
        finally:
            compose("start", target)
        during = reads.result()
        first_write, first_write_s, written_id = writes.result()

    wait_for(probe.ready)
    recovery = sample_reads(probe, time.perf_counter(), samples=samples)
    recovery_id = f"{probe_id}_recovery"
    probe.write(recovery_id)
    verify_s = wait_for(lambda: probe.verified(recovery_id, target) and (
        written_id is None or probe.verified(written_id, target)
    ))
    print(f"  read {during['success']}/{during['n']}, first write {first_write}, "
          f"first successful write {first_write_s}s, replicas verified", flush=True)
    return [
        dict(meta, phase="baseline", **baseline),
        dict(meta, phase="during", **during, stop_s=round(start - stop_start, 3),
             first_write_status=first_write, first_write_s=first_write_s),
        dict(meta, phase="recovery", **recovery, recovery_write_status="SUCCESS",
             verified_replicas="true", verification_s=verify_s),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", choices=("all", "mongo", "clickhouse"), default="all")
    parser.add_argument("--downtime", type=int, nargs="+", default=[10, 20, 30])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--samples", type=int, default=500, help="baseline and recovery reads")
    parser.add_argument("--scenario", choices=("primary_down", "secondary_down", "node1_down", "node2_down"))
    parser.add_argument("--output", type=Path, default=OUT_CSV)
    args = parser.parse_args()
    if min(*args.downtime, args.runs, args.samples) <= 0:
        parser.error("downtime, runs and samples must be positive")
    if args.output.resolve() == OUT_CSV.with_name("postgres_ha_downtime_metrics.csv").resolve():
        parser.error("use a separate output file from PostgreSQL E8")

    suites = {
        "mongo": ("MongoDB", MongoProbe, ("primary_down", "secondary_down")),
        "clickhouse": ("ClickHouse", ClickHouseProbe, ("node1_down", "node2_down")),
    }
    selected = tuple(suites) if args.database == "all" else (args.database,)
    if args.scenario and not any(args.scenario in suites[key][2] for key in selected):
        parser.error("scenario does not apply to the selected database")
    batch = new_run_id("e8") + "_" + uuid4().hex[:8]
    for key in selected:
        database, factory, scenarios = suites[key]
        cases = [scenario for scenario in scenarios if args.scenario in (None, scenario)]
        if not cases:
            continue
        with factory() as probe:
            for run in range(1, args.runs + 1):
                for downtime in args.downtime:
                    for scenario in cases:
                        rows = run_scenario(probe, database, scenario, downtime, args.samples, f"{batch}_{run}")
                        append_rows(args.output, rows)
    print(f"Results appended to {args.output}", flush=True)


if __name__ == "__main__":
    main()
