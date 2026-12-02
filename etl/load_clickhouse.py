"""Load canonical Parquet batches into ClickHouse (fact_occurrences)."""

import os
import sys
import time
from datetime import date
from pathlib import Path

import clickhouse_connect
import polars as pl
from dotenv import load_dotenv

load_dotenv()


def get_client():
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(os.getenv("BIOTRACK_CLICKHOUSE_HTTP_PORT", os.getenv("CLICKHOUSE_HTTP_PORT", "8123"))),
        username=os.getenv("CLICKHOUSE_USER", "biotrack"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
        database=os.getenv("CLICKHOUSE_DB", "biotrack"),
    )


def load_batch(parquet_path: Path, chunk_size: int = 50_000) -> None:
    t0 = time.perf_counter()
    df = pl.read_parquet(parquet_path)
    client = get_client()

    cols = [
        "gbif_id", "event_date", "event_year", "event_month",
        "kingdom", "phylum", "class_name", "order_name", "family", "genus", "species",
        "scientific_name", "state_province", "basis_of_record", "occurrence_status",
        "individual_count", "decimal_latitude", "decimal_longitude",
    ]

    rows = []
    for r in df.iter_rows(named=True):
        ev_date = r["event_date"] if r.get("event_date") is not None else date(1970, 1, 1)
        rows.append([
            int(r["gbif_id"]),
            ev_date,
            int(r["event_year"]) if r.get("event_year") is not None else 1970,
            int(r["event_month"]) if r.get("event_month") is not None else 1,
            str(r.get("kingdom") or ""),
            str(r.get("phylum") or ""),
            str(r.get("class") or ""),
            str(r.get("order") or ""),
            str(r.get("family") or ""),
            str(r.get("genus") or ""),
            str(r.get("species") or ""),
            str(r.get("scientificName") or ""),
            str(r.get("stateProvince") or ""),
            str(r.get("basisOfRecord") or ""),
            str(r.get("occurrenceStatus") or ""),
            int(r["individualCount"]) if r.get("individualCount") is not None else 0,
            float(r["decimalLatitude"]),
            float(r["decimalLongitude"]),
        ])
        if len(rows) >= chunk_size:
            client.insert("fact_occurrences", rows, column_names=cols)
            rows.clear()

    if rows:
        client.insert("fact_occurrences", rows, column_names=cols)

    elapsed = time.perf_counter() - t0
    print(f"[ClickHouse] Loaded {df.height:,} rows from {parquet_path.name} in {elapsed:.2f}s ({df.height / elapsed:,.0f} rec/s)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python etl/load_clickhouse.py <path_to_parquet>")
        sys.exit(1)
    load_batch(Path(sys.argv[1]))
