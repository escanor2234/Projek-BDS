"""Load canonical Parquet batches into PostgreSQL + PostGIS (3NF + Partitioned).

Matches database/postgres/schema.sql:
- `taxa` (taxon_key PK)
- `datasets` (dataset_key PK)
- `occurrences` (PARTITIONED BY RANGE (event_year), geom is GENERATED ALWAYS)
- `occurrence_raw` (verbatim GBIF payload + lineage for reconstruction)
"""

import io
import json
import hashlib
import os
import sys
import time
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


def load_batch(parquet_path: Path) -> None:
    t0 = time.perf_counter()
    df = pl.read_parquet(parquet_path)

    # Filter baris yang punya taxonKey dan datasetKey valid
    df = df.filter(
        pl.col("taxonKey").is_not_null()
        & pl.col("datasetKey").is_not_null()
    )

    with psycopg.connect(get_dsn()) as conn:
        with conn.cursor() as cur:
            # 1. Insert unique taxa
            taxa_df = df.unique(subset=["taxonKey"], keep="first")
            insert_taxa_sql = """
                INSERT INTO taxa (
                    taxon_key, scientific_name, taxon_rank, kingdom, phylum,
                    class, order_name, family, genus, species, species_key
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (taxon_key) DO NOTHING
            """
            taxa_rows = [
                (
                    str(r["taxonKey"]),
                    str(r["scientificName"]),
                    str(r["taxonRank"]) if r.get("taxonRank") is not None else None,
                    str(r["kingdom"]) if r.get("kingdom") is not None else None,
                    str(r["phylum"]) if r.get("phylum") is not None else None,
                    str(r["class"]) if r.get("class") is not None else None,
                    str(r["order"]) if r.get("order") is not None else None,
                    str(r["family"]) if r.get("family") is not None else None,
                    str(r["genus"]) if r.get("genus") is not None else None,
                    str(r["species"]) if r.get("species") is not None else None,
                    str(r["speciesKey"]) if r.get("speciesKey") is not None else None,
                )
                for r in taxa_df.iter_rows(named=True)
            ]
            cur.executemany(insert_taxa_sql, taxa_rows)

            # 2. Insert unique datasets
            ds_df = df.unique(subset=["datasetKey"], keep="first")
            insert_ds_sql = """
                INSERT INTO datasets (dataset_key, publishing_org_key, license)
                VALUES (%s, %s, %s)
                ON CONFLICT (dataset_key) DO NOTHING
            """
            ds_rows = [
                (
                    str(r["datasetKey"]),
                    str(r.get("publishingOrgKey") or "UNKNOWN"),
                    str(r.get("license") or "UNKNOWN"),
                )
                for r in ds_df.iter_rows(named=True)
            ]
            cur.executemany(insert_ds_sql, ds_rows)

            # 3. Bulk COPY into occurrences (geom is GENERATED ALWAYS)
            buf = io.StringIO()
            for r in df.iter_rows(named=True):
                ev_date = r["event_date"] if r.get("event_date") is not None else date(1970, 1, 1)
                ev_year = int(r["event_year"]) if r.get("event_year") is not None else ev_date.year
                ev_month = int(r["event_month"]) if r.get("event_month") is not None else ev_date.month
                ev_day = int(r["event_day"]) if r.get("event_day") is not None else ev_date.day

                row_vals = [
                    str(r["gbif_id"]),
                    str(r["taxonKey"]),
                    str(r["datasetKey"]),
                    str(ev_date),
                    str(ev_year),
                    str(ev_month),
                    str(ev_day),
                    str(r["decimalLatitude"]),
                    str(r["decimalLongitude"]),
                    str(r.get("stateProvince") or "UNKNOWN").replace("\t", " ").replace("\n", " "),
                    str(r.get("basisOfRecord") or "UNKNOWN"),
                    str(r.get("occurrenceStatus") or "PRESENT"),
                ]
                buf.write("\t".join(row_vals) + "\n")

            buf.seek(0)
            copy_sql = """
                COPY occurrences (
                    gbif_id, taxon_key, dataset_key, event_date, event_year,
                    event_month, event_day, decimal_latitude, decimal_longitude,
                    state_province, basis_of_record, occurrence_status
                ) FROM STDIN WITH (FORMAT text, NULL '')
            """
            with cur.copy(copy_sql) as copy:
                copy.write(buf.read())

            # 4. Raw / bronze layer: verbatim GBIF row + lineage.
            #    Streamed through a temp table so RAM stays flat for 300K rows.
            cur.execute(
                """
                CREATE TEMP TABLE IF NOT EXISTS occurrence_raw_stage (
                    gbif_id     BIGINT,
                    payload     JSONB,
                    source_file TEXT,
                    source_row  INTEGER,
                    payload_hash TEXT
                ) ON COMMIT DROP
                """
            )

            copy_raw_sql = """
                COPY occurrence_raw_stage (
                    gbif_id, payload, source_file, source_row, payload_hash
                ) FROM STDIN WITH (FORMAT text, NULL '')
            """

            def _payload(row: dict) -> str:
                clean = {
                    k: (v.isoformat() if isinstance(v, date) else v)
                    for k, v in row.items()
                }
                body = json.dumps(
                    clean, ensure_ascii=False, default=str,
                    sort_keys=True, separators=(",", ":"),
                )
                # COPY text format: escape backslashes so JSON escapes survive intact
                return body.replace("\\", "\\\\")

            chunk = []
            with cur.copy(copy_raw_sql) as copy_raw:
                for row_idx, r in enumerate(df.iter_rows(named=True)):
                    body = _payload(r)
                    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
                    chunk.append(
                        f"{int(r['gbif_id'])}\t{body}\t{parquet_path.name}\t{row_idx}\t{digest}\n"
                    )
                    if len(chunk) >= 10_000:
                        copy_raw.write("".join(chunk))
                        chunk.clear()
                if chunk:
                    copy_raw.write("".join(chunk))

            cur.execute(
                """
                INSERT INTO occurrence_raw (
                    gbif_id, payload, source_file, source_row, payload_hash
                )
                SELECT gbif_id, payload, source_file, source_row, payload_hash
                FROM occurrence_raw_stage
                ON CONFLICT (gbif_id) DO NOTHING
                """
            )
        conn.commit()

    elapsed = time.perf_counter() - t0
    print(f"[PostgreSQL] Loaded {df.height:,} rows from {parquet_path.name} in {elapsed:.2f}s ({df.height / elapsed:,.0f} rec/s)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python etl/load_postgres.py <path_to_parquet>")
        sys.exit(1)
    load_batch(Path(sys.argv[1]))
