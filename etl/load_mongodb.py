"""Load canonical Parquet batches into MongoDB (observation_metadata)."""

import os
import sys
import time
from pathlib import Path

import polars as pl
from dotenv import load_dotenv
from pymongo import MongoClient, UpdateOne

load_dotenv()


def get_client() -> MongoClient:
    host = os.getenv("MONGO_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_MONGO_PORT", os.getenv("MONGO_PORT", "27017"))
    user = os.getenv("MONGO_INITDB_ROOT_USERNAME", "biotrack")
    password = os.getenv("MONGO_INITDB_ROOT_PASSWORD", "biotrack_pass")
    return MongoClient(f"mongodb://{user}:{password}@{host}:{port}/?authSource=admin")


def load_batch(parquet_path: Path, chunk_size: int = 5000) -> None:
    t0 = time.perf_counter()
    df = pl.read_parquet(parquet_path)
    db_name = os.getenv("MONGO_DB", "biotrack")

    client = get_client()
    col = client[db_name]["observation_metadata"]

    ops = []
    for r in df.iter_rows(named=True):
        sparse = {
            k: r[k]
            for k in (
                "verbatimScientificName", "coordinateUncertaintyInMeters",
                "coordinatePrecision", "elevation", "depth", "individualCount",
                "publishingOrgKey", "basisOfRecord", "institutionCode", "license",
            )
            if r.get(k) is not None
        }
        doc = {
            "_id": int(r["gbif_id"]),
            "gbif_id": int(r["gbif_id"]),
            "taxonomy": {
                "kingdom": r.get("kingdom"),
                "phylum": r.get("phylum"),
                "class": r.get("class"),
                "order": r.get("order"),
                "family": r.get("family"),
                "genus": r.get("genus"),
                "species": r.get("species"),
                "scientificName": r.get("scientificName"),
            },
            "location": {
                "type": "Point",
                "coordinates": [float(r["decimalLongitude"]), float(r["decimalLatitude"])],
                "stateProvince": r.get("stateProvince"),
                "locality": r.get("locality"),
            },
            "event_date": str(r["event_date"]) if r.get("event_date") is not None else None,
            "event_year": int(r["event_year"]) if r.get("event_year") is not None else None,
            "sparse_attributes": sparse,
        }
        ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": doc}, upsert=True))
        if len(ops) >= chunk_size:
            col.bulk_write(ops, ordered=False)
            ops.clear()

    if ops:
        col.bulk_write(ops, ordered=False)

    elapsed = time.perf_counter() - t0
    print(f"[MongoDB] Loaded {df.height:,} rows from {parquet_path.name} in {elapsed:.2f}s ({df.height / elapsed:,.0f} rec/s)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python etl/load_mongodb.py <path_to_parquet>")
        sys.exit(1)
    load_batch(Path(sys.argv[1]))
