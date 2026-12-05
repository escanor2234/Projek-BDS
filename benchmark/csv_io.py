"""Shared CSV helpers for benchmark results.

Goals:
- Never mix two different headers in one file.
- Migrate an existing file by adding missing columns (old rows stay valid).
- Tag every new row with a run_id so repeated experiments can be separated.

Usage:
    from csv_io import append_rows, new_run_id
    run_id = new_run_id("pg")
    append_rows(OUT_CSV, [{"kode": "E2.1", "run_id": run_id, ...}])
"""

from __future__ import annotations

import csv
import datetime
from pathlib import Path


def new_run_id(prefix: str = "") -> str:
    """Timestamp-based run id, e.g. pg_20261205_101500."""
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}" if prefix else stamp


def _read(path: Path) -> tuple[list[str], list[dict]]:
    if not path.exists() or path.stat().st_size == 0:
        return [], []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        rows = list(reader)
    return header, rows


def _rewrite(path: Path, header: list[str], rows: list[dict]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=header, restval="", extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def append_rows(path: Path, rows, migrate: bool = True) -> list[str]:
    """Append rows safely, widening the header when new columns appear."""
    path = Path(path)
    if isinstance(rows, dict):
        rows = [rows]
    rows = list(rows)
    if not rows:
        return []

    new_keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in new_keys:
                new_keys.append(key)

    header, existing = _read(path)
    had_header = bool(header)

    if had_header:
        missing = [key for key in new_keys if key not in header]
        if missing:
            if not migrate:
                raise ValueError(
                    f"{path.name}: header tidak punya kolom {missing} "
                    f"(set migrate=True untuk menambah otomatis)"
                )
            header = header + missing
            _rewrite(path, header, existing)
    else:
        header = new_keys
        path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=header, restval="", extrasaction="ignore"
        )
        if not had_header:
            writer.writeheader()
        writer.writerows(rows)

    return header


def read_rows(path: Path) -> list[dict]:
    return _read(Path(path))[1]
