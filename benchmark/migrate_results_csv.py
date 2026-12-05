"""One-time migration: make every result CSV header consistent and add run_id.

- Adds a `run_id` column when missing.
- Fills old rows with run_id = "legacy".
- Keeps every existing column/value intact.
- Does not touch benchmark/results/archive/.

Usage:
    python benchmark/migrate_results_csv.py
"""

from __future__ import annotations

import csv
from pathlib import Path

RESULTS = Path("benchmark/results")


def migrate(path: Path) -> None:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        rows = list(reader)

    if not header:
        print(f"SKIP  {path.name}: kosong / tanpa header")
        return

    changed = False
    if "run_id" not in header:
        header.append("run_id")
        changed = True

    for row in rows:
        if not row.get("run_id"):
            row["run_id"] = "legacy"
            changed = True

    if not changed:
        print(f"OK    {path.name}: sudah konsisten ({len(rows)} baris)")
        return

    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=header, restval="", extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)
    print(f"FIX   {path.name}: {len(rows)} baris, {len(header)} kolom")


def main() -> None:
    if not RESULTS.exists():
        raise SystemExit(f"Folder tidak ditemukan: {RESULTS}")
    for path in sorted(RESULTS.glob("*.csv")):
        migrate(path)


if __name__ == "__main__":
    main()
