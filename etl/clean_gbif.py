"""Polars ETL & Cleaning for GBIF Indonesia dataset.

Reads datasets/gbif_indonesia.csv (tab-separated Darwin Core),
cleans & validates records, and outputs 3 canonical Parquet batches
of 300,000 rows each into data/processed/.
"""

from pathlib import Path
import polars as pl

INPUT_CSV = Path("datasets/gbif_indonesia.csv")
OUTPUT_DIR = Path("data/processed")
BATCH_SIZE = 300_000


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Membaca {INPUT_CSV} dengan Polars...")

    # Scan TSV secara lazy agar hemat memori
    lf = pl.scan_csv(
        INPUT_CSV,
        separator="\t",
        ignore_errors=True,
        infer_schema_length=10000,
    )

    cleaned = (
        lf.filter(
            pl.col("gbifID").is_not_null()
            & pl.col("decimalLatitude").is_not_null()
            & pl.col("decimalLongitude").is_not_null()
            & pl.col("decimalLatitude").is_between(-90.0, 90.0)
            & pl.col("decimalLongitude").is_between(-180.0, 180.0)
            & pl.col("scientificName").is_not_null()
            & (pl.col("scientificName").str.strip_chars() != "")
        )
        .unique(subset=["gbifID"], keep="first")
        .with_columns(
            pl.col("gbifID").cast(pl.Int64).alias("gbif_id"),
            pl.col("eventDate")
            .str.slice(0, 10)
            .str.to_date("%Y-%m-%d", strict=False)
            .alias("event_date"),
        )
        .with_columns(
            pl.coalesce([pl.col("year").cast(pl.Int16, strict=False), pl.col("event_date").dt.year().cast(pl.Int16)]).alias("event_year"),
            pl.coalesce([pl.col("month").cast(pl.Int8, strict=False), pl.col("event_date").dt.month().cast(pl.Int8)]).alias("event_month"),
            pl.coalesce([pl.col("day").cast(pl.Int8, strict=False), pl.col("event_date").dt.day().cast(pl.Int8)]).alias("event_day"),
        )
        .limit(BATCH_SIZE * 3)
    )

    df = cleaned.collect(engine="streaming")
    total = df.height
    print(f"Total data bersih yang diambil: {total:,} baris")

    for idx in range(3):
        start = idx * BATCH_SIZE
        batch = df.slice(start, BATCH_SIZE)
        if batch.height == 0:
            break
        out_path = OUTPUT_DIR / f"batch_{idx + 1}_300k.parquet"
        batch.write_parquet(out_path, compression="zstd")
        print(f"Tersimpan: {out_path} ({batch.height:,} baris)")


if __name__ == "__main__":
    main()
