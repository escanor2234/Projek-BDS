"""Verify that PostgreSQL can reconstruct the original GBIF rows.

Checks two things for a random sample of gbif_id:
1. RAW layer  : occurrence_raw.payload must equal the source Parquet row.
2. MODELED    : occurrences + taxa + datasets must match the source fields
                after the documented normalization rules.

Usage:
    python etl/verify_reconstruction.py data/processed/batch_1_300k.parquet --sample 500
"""

import argparse
import json
import os
import random
from datetime import date
from pathlib import Path

import polars as pl
import psycopg
from dotenv import load_dotenv

load_dotenv()


def get_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", "15432")
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def norm(value):
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return value


def source_row(row: dict) -> dict:
    """Normalize a Parquet row to JSON-compatible values (same rules as loader)."""
    return {k: norm(v) for k, v in row.items()}


def expected_modeled(src: dict) -> dict:
    province = (src.get("stateProvince") or "UNKNOWN")
    province = str(province).replace("\t", " ").replace("\n", " ")
    return {
        "scientific_name": src.get("scientificName"),
        "event_date": src.get("event_date") or "1970-01-01",
        "decimal_latitude": src.get("decimalLatitude"),
        "decimal_longitude": src.get("decimalLongitude"),
        "state_province": province,
        "basis_of_record": str(src.get("basisOfRecord") or "UNKNOWN"),
        "occurrence_status": str(src.get("occurrenceStatus") or "PRESENT"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("parquet", type=Path)
    parser.add_argument("--sample", type=int, default=500)
    args = parser.parse_args()

    df = pl.read_parquet(args.parquet)
    rows = {int(r["gbif_id"]): source_row(r) for r in df.iter_rows(named=True)}
    ids = random.sample(list(rows), min(args.sample, len(rows)))

    with psycopg.connect(get_dsn()) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT o.gbif_id, t.scientific_name, o.event_date::text,
                   o.decimal_latitude, o.decimal_longitude, o.state_province,
                   o.basis_of_record, o.occurrence_status,
                   r.payload::text
            FROM occurrences o
            JOIN taxa t       ON t.taxon_key  = o.taxon_key
            JOIN datasets d   ON d.dataset_key = o.dataset_key
            JOIN occurrence_raw r ON r.gbif_id = o.gbif_id
            WHERE o.gbif_id = ANY(%s)
            """,
            (ids,),
        )
        db_rows = {int(r[0]): r for r in cur.fetchall()}

        cur.execute("SELECT count(*) FROM occurrence_raw")
        raw_count = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM occurrences")
        occ_count = cur.fetchone()[0]

    raw_match = raw_missing = 0
    field_mismatch = {
        "scientific_name": 0, "event_date": 0, "decimal_latitude": 0,
        "decimal_longitude": 0, "state_province": 0, "basis_of_record": 0,
        "occurrence_status": 0,
    }
    missing_in_db = []

    for gid in ids:
        row = db_rows.get(gid)
        if row is None:
            missing_in_db.append(gid)
            continue

        payload = json.loads(row[8])
        if payload == rows[gid]:
            raw_match += 1
        else:
            raw_missing += 1

        exp = expected_modeled(rows[gid])
        actual = {
            "scientific_name": row[1],
            "event_date": row[2],
            "decimal_latitude": row[3],
            "decimal_longitude": row[4],
            "state_province": row[5],
            "basis_of_record": row[6],
            "occurrence_status": row[7],
        }
        for key, value in actual.items():
            if value != exp[key]:
                field_mismatch[key] += 1

    print(f"Parquet      : {args.parquet.name} ({df.height:,} rows)")
    print(f"DB total     : occurrences={occ_count:,}  occurrence_raw={raw_count:,}")
    print(f"Sample       : {len(ids)}")
    print(f"RAW layer    : match={raw_match}  mismatch={raw_missing}  missing={len(missing_in_db)}")
    print("MODELED      :")
    for key, count in field_mismatch.items():
        print(f"  {key:<20} mismatch={count}")

    total_modeled = sum(field_mismatch.values())
    print(f"Modeled total mismatch: {total_modeled} dari {len(ids)} sampel x 7 field")
    if missing_in_db:
        print(f"Contoh id hilang: {missing_in_db[:5]}")


if __name__ == "__main__":
    main()
