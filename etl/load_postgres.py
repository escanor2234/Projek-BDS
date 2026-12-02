"""Load canonical Parquet batches into PostgreSQL + PostGIS (normalized).

Populates `taxonomy` first, then bulk-loads `occurrences` via COPY.
"""

import io
import os
import sys
import time
from pathlib import Path

import polars as pl
import psycopg
from dotenv import load_dotenv

load_dotenv()


def get_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", os.getenv("POSTGRES_PORT", "5432"))
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def load_batch(parquet_path: Path) -> None:
    t0 = time.perf_counter()
    df = pl.read_parquet(parquet_path)

    # 1. Ekstrak taksonomi unik
    taxon_cols = [
        "taxonKey", "speciesKey", "kingdom", "phylum", "class", "order",
        "family", "genus", "species", "infraspecificEpithet", "taxonRank", "scientificName",
    ]
    tax_df = (
        df.select([c for c in taxon_cols if c in df.columns])
        .unique(subset=["scientificName", "taxonRank"])
        .fill_null("")
    )

    with psycopg.connect(get_dsn()) as conn:
        with conn.cursor() as cur:
            # Insert taxonomy
            insert_tax_sql = """
                INSERT INTO taxonomy (
                    taxon_key, species_key, kingdom, phylum, class_name, order_name,
                    family, genus, species, infraspecific_epithet, taxon_rank, scientific_name
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (scientific_name, taxon_rank) DO NOTHING
            """
            tax_rows = [
                (
                    int(r["taxonKey"]) if str(r.get("taxonKey", "")).isdigit() else None,
                    int(r["speciesKey"]) if str(r.get("speciesKey", "")).isdigit() else None,
                    r.get("kingdom") or None,
                    r.get("phylum") or None,
                    r.get("class") or None,
                    r.get("order") or None,
                    r.get("family") or None,
                    r.get("genus") or None,
                    r.get("species") or None,
                    r.get("infraspecificEpithet") or None,
                    r.get("taxonRank") or None,
                    r["scientificName"],
                )
                for r in tax_df.iter_rows(named=True)
            ]
            cur.executemany(insert_tax_sql, tax_rows)

            # Ambil mapping (scientific_name, taxon_rank) -> taxon_id
            cur.execute("SELECT taxon_id, scientific_name, COALESCE(taxon_rank, '') FROM taxonomy")
            taxon_map = {(sci, rank): tid for tid, sci, rank in cur.fetchall()}

            # 2. Siapkan buffer CSV untuk COPY ke occurrences
            buf = io.StringIO()
            for r in df.iter_rows(named=True):
                tid = taxon_map.get((r["scientificName"], r.get("taxonRank") or ""))
                lat = r["decimalLatitude"]
                lon = r["decimalLongitude"]
                wkt = f"SRID=4326;POINT({lon} {lat})"
                ind_cnt = r.get("individualCount")
                ind_cnt_str = str(int(ind_cnt)) if ind_cnt is not None else ""
                unc = r.get("coordinateUncertaintyInMeters")
                unc_str = str(float(unc)) if unc is not None else ""
                row_vals = [
                    str(r["gbif_id"]),
                    str(tid) if tid is not None else "",
                    str(r.get("datasetKey") or ""),
                    str(r.get("occurrenceID") or ""),
                    str(r.get("publishingOrgKey") or ""),
                    str(r.get("basisOfRecord") or ""),
                    str(r.get("occurrenceStatus") or ""),
                    ind_cnt_str,
                    str(r.get("countryCode") or ""),
                    str(r.get("stateProvince") or ""),
                    str(r.get("locality") or "").replace("\t", " ").replace("\n", " "),
                    str(r["event_date"]) if r.get("event_date") is not None else "",
                    str(r["event_year"]) if r.get("event_year") is not None else "",
                    str(r["event_month"]) if r.get("event_month") is not None else "",
                    str(r["event_day"]) if r.get("event_day") is not None else "",
                    str(lat),
                    str(lon),
                    unc_str,
                    wkt,
                    str(r.get("license") or ""),
                ]
                buf.write("\t".join(row_vals) + "\n")

            buf.seek(0)
            copy_sql = """
                COPY occurrences (
                    gbif_id, taxon_id, dataset_key, occurrence_id, publishing_org_key,
                    basis_of_record, occurrence_status, individual_count, country_code,
                    state_province, locality, event_date, event_year, event_month,
                    event_day, decimal_latitude, decimal_longitude, coordinate_uncertainty_m,
                    geom, license
                ) FROM STDIN WITH (FORMAT text, NULL '')
            """
            with cur.copy(copy_sql) as copy:
                copy.write(buf.read())
        conn.commit()

    elapsed = time.perf_counter() - t0
    print(f"[PostgreSQL] Loaded {df.height:,} rows from {parquet_path.name} in {elapsed:.2f}s ({df.height / elapsed:,.0f} rec/s)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python etl/load_postgres.py <path_to_parquet>")
        sys.exit(1)
    load_batch(Path(sys.argv[1]))
