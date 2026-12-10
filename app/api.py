"""BioTrack FastAPI Query Router & Benchmark Aggregator.

Routes:
- /health: live health of ClickHouse (node 1 & 2), PostgreSQL/HAProxy, MongoDB
- /api/analytics/*: live OLAP aggregations from ClickHouse
- /api/occurrences*: explorer search & hybrid detail lookup
- /api/benchmarks/summary: unified real CSV metrics from benchmark/results/
"""

import csv
import json
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Optional

import clickhouse_connect
import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pymongo import MongoClient

load_dotenv()

RESULTS_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "results"

app = FastAPI(title="BioTrack Hybrid Storage API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _ch_client(port_env: str = "BIOTRACK_CLICKHOUSE_HTTP_PORT", default_port: str = "18123"):
    return clickhouse_connect.get_client(
        host=os.getenv("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(os.getenv(port_env, default_port)),
        username=os.getenv("CLICKHOUSE_USER", "biotrack"),
        password=os.getenv("CLICKHOUSE_PASSWORD", "biotrack_pass"),
        database=os.getenv("CLICKHOUSE_DB", "biotrack"),
        connect_timeout=2,
    )


def _pg_dsn() -> str:
    host = os.getenv("POSTGRES_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_HAPROXY_RO_PORT", os.getenv("BIOTRACK_POSTGRES_PRIMARY_PORT", "15432"))
    user = os.getenv("POSTGRES_USER", "biotrack")
    password = os.getenv("POSTGRES_PASSWORD", "biotrack_pass")
    db = os.getenv("POSTGRES_DB", "biotrack")
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def _mongo_client() -> MongoClient:
    host = os.getenv("MONGO_HOST", "127.0.0.1")
    port = os.getenv("BIOTRACK_MONGO_PORT", "37017")
    user = os.getenv("MONGO_INITDB_ROOT_USERNAME", "biotrack")
    password = os.getenv("MONGO_INITDB_ROOT_PASSWORD", "biotrack_pass")
    return MongoClient(
        f"mongodb://{user}:{password}@{host}:{port}/?authSource=admin&directConnection=true",
        serverSelectionTimeoutMS=1500,
    )


def _parse_mb(val: str) -> Optional[float]:
    if not val:
        return None
    m = re.match(r"^\s*([\d.]+)\s*(MB|MiB|GB|GiB|kB|B)?", val, re.IGNORECASE)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or "MB").lower()
    if unit in ("gb", "gib"):
        return round(num * 1024, 2)
    if unit in ("kb",):
        return round(num / 1024, 2)
    return round(num, 2)


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _ha_results(pg_rows: list[dict]) -> list[dict]:
    def text(row, key):
        return (row.get(key) or "").strip() or None

    def number(row, key, cast=float):
        value = text(row, key)
        return cast(value) if value is not None else None

    def boolean(row, key):
        return {"true": True, "false": False}.get((text(row, key) or "").lower())

    def samples(row):
        counts = {key: number(row, key, int) for key in ("n", "success", "error")}
        n, error = counts["n"], counts["error"]
        return {
            **counts,
            "error_rate_pct": round(error / n * 100, 2) if n and error is not None else None,
            **{key: number(row, key) for key in ("p50_ms", "p95_ms", "p99_ms")},
        }

    e8 = []
    pg_ha = _read_csv(RESULTS_DIR / "postgres_ha_downtime_metrics.csv")
    for row in pg_ha:
        phase, listener = text(row, "phase"), text(row, "listener")
        downtime, status = text(row, "downtime_s"), text(row, "write_status")
        first_read = number(row, "failover_s")  # PG times the first successful read from downtime start.
        e8.append({
            "database": "PostgreSQL + HAProxy",
            "run_id": text(row, "run_id"),
            "scale": "900K",
            "scenario": text(row, "scenario"),
            "listener": listener,
            "path": f"HAProxy {listener.upper()}" if listener else None,
            "phase": phase,
            "downtime_s": number(row, "downtime_s"),
            "downtime": f"{downtime}s" if downtime is not None else None,
            **samples(row),
            "failover_time_s": first_read,
            "first_read_s": first_read,
            "write_status": status,
            "first_write_status": status if phase == "during" else None,
            "first_write_s": None,  # Probe latency is not time to first successful write.
            "recovery_write_status": status if phase == "recovery_write" else None,
            "write_latency_ms": number(row, "write_latency_ms"),
            "verified_primary": boolean(row, "verified_primary"),
            "verified_replica": boolean(row, "verified_replica"),
        })

    if not pg_ha:
        for row in pg_rows:
            if row["kode"].startswith("E8."):
                e8.append({
                    "database": "PostgreSQL + HAProxy",
                    "scale": row["skala"],
                    "failover_time_s": number(row, "failover_time_s"),
                    "error_rate_pct": number(row, "error_rate_pct"),
                    "avg_ms": number(row, "latency_avg_ms"),
                    "p50_ms": None,
                    "p95_ms": number(row, "latency_p95_ms"),
                    "p99_ms": None,
                    "write_status": None,
                })

    for row in _read_csv(RESULTS_DIR / "ha_downtime_mongo_ch.csv"):
        e8.append({
            **{key: text(row, key) for key in (
                "run_id", "database", "scenario", "target", "phase",
                "first_write_status", "recovery_write_status",
            )},
            **samples(row),
            **{key: number(row, key) for key in (
                "downtime_s", "first_read_s", "first_write_s", "stop_s", "verification_s",
            )},
            "verified_replicas": boolean(row, "verified_replicas"),
        })
    return e8


@app.get("/health")
def health():
    status = {}

    # ClickHouse Node 1 & 2
    for label, p_env, d_port in [
        ("clickhouse_1", "BIOTRACK_CLICKHOUSE_HTTP_PORT", "18123"),
        ("clickhouse_2", "BIOTRACK_CLICKHOUSE_HTTP_PORT_2", "18124"),
    ]:
        try:
            c = _ch_client(p_env, d_port)
            cnt = c.query("SELECT count() FROM fact_occurrences").first_row[0]
            status[label] = {"status": "healthy", "rows": int(cnt)}
        except Exception as e:
            status[label] = {"status": "offline", "detail": str(e)[:120]}

    # PostgreSQL (via HAProxy or direct)
    try:
        with psycopg.connect(_pg_dsn(), connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM occurrences")
                cnt = cur.fetchone()[0]
        status["postgres"] = {"status": "healthy", "rows": int(cnt)}
    except Exception as e:
        status["postgres"] = {"status": "offline", "detail": str(e)[:120]}

    # MongoDB
    try:
        mc = _mongo_client()
        cnt = mc[os.getenv("MONGO_DB", "biotrack")]["observation_metadata"].estimated_document_count()
        status["mongodb"] = {"status": "healthy", "rows": int(cnt)}
    except Exception as e:
        status["mongodb"] = {"status": "offline", "detail": str(e)[:120]}

    return {"services": status}


@app.get("/api/analytics/annual")
def analytics_annual():
    try:
        c = _ch_client()
        rows = c.query(
            """
            SELECT event_year, count() AS total, sum(individual_count) AS individuals
            FROM fact_occurrences
            GROUP BY event_year
            ORDER BY event_year
            """
        ).result_rows
        return [{"year": int(r[0]), "observations": int(r[1]), "individuals": int(r[2] or 0)} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {e}")


@app.get("/api/analytics/taxonomy")
def analytics_taxonomy(limit: int = Query(15, ge=1, le=50)):
    try:
        c = _ch_client()
        by_kingdom = c.query(
            """
            SELECT if(kingdom = '', 'UNKNOWN', kingdom) AS k, count() AS total
            FROM fact_occurrences
            GROUP BY k
            ORDER BY total DESC
            LIMIT 10
            """
        ).result_rows
        top_families = c.query(
            """
            SELECT if(kingdom = '', 'UNKNOWN', kingdom) AS k,
                   if(family = '', 'UNKNOWN', family) AS f,
                   count() AS total
            FROM fact_occurrences
            WHERE family != ''
            GROUP BY k, f
            ORDER BY total DESC
            LIMIT {lim:UInt32}
            """,
            parameters={"lim": limit},
        ).result_rows
        return {
            "kingdoms": [{"kingdom": r[0], "observations": int(r[1])} for r in by_kingdom],
            "top_families": [{"kingdom": r[0], "family": r[1], "observations": int(r[2])} for r in top_families],
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {e}")


@app.get("/api/analytics/provinces")
def analytics_provinces(limit: int = Query(15, ge=1, le=50)):
    try:
        c = _ch_client()
        rows = c.query(
            """
            SELECT if(state_province = '', 'UNKNOWN', state_province) AS prov, count() AS total
            FROM fact_occurrences
            WHERE state_province != '' AND state_province != 'UNKNOWN'
            GROUP BY prov
            ORDER BY total DESC
            LIMIT {lim:UInt32}
            """,
            parameters={"lim": limit},
        ).result_rows
        return [{"province": r[0], "observations": int(r[1])} for r in rows]
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {e}")


@app.get("/api/occurrences")
def list_occurrences(
    kingdom: Optional[str] = None,
    year: Optional[int] = None,
    province: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
):
    try:
        c = _ch_client()
        where = ["1=1"]
        params: dict = {"lim": limit}
        if kingdom and kingdom != "ALL":
            where.append("kingdom = {kingdom:String}")
            params["kingdom"] = kingdom
        if year:
            where.append("event_year = {year:UInt16}")
            params["year"] = year
        if province and province != "ALL":
            where.append("state_province = {province:String}")
            params["province"] = province
        if search:
            where.append("positionCaseInsensitive(scientific_name, {q:String}) > 0")
            params["q"] = search

        sql = f"""
            SELECT gbif_id, scientific_name, kingdom, family, species,
                   event_date, event_year, state_province, basis_of_record,
                   decimal_latitude, decimal_longitude
            FROM fact_occurrences
            WHERE {' AND '.join(where)}
            ORDER BY event_year DESC, gbif_id DESC
            LIMIT {{lim:UInt32}}
        """
        rows = c.query(sql, parameters=params).result_rows

        def _enrich_row(item):
            idx, r = item
            gid = int(r[0])
            sci = r[1] or ""
            sp = r[4] or ""
            media = _lookup_gbif_media(gid, sp, sci, idx)
            return {
                "gbif_id": gid,
                "scientific_name": sci,
                "kingdom": r[2],
                "family": r[3],
                "species": sp,
                "event_date": str(r[5]),
                "event_year": int(r[6]),
                "state_province": r[7],
                "basis_of_record": r[8],
                "latitude": float(r[9]),
                "longitude": float(r[10]),
                "image_url": media.get("image_url"),
                "media_source": media.get("media_source"),
            }

        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(_enrich_row, enumerate(rows)))
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {e}")


def _fetch_json(url: str, timeout: float = 2.5) -> Optional[dict]:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "BioTrack-UNS/1.0 (https://www.gbif.org)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


@lru_cache(maxsize=512)
def _lookup_wikipedia_species(name: str) -> dict:
    clean = (name or "").strip()
    if not clean:
        return {}
    slug = urllib.parse.quote(clean.replace(" ", "_"))
    data = _fetch_json(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
    if not data or data.get("type") == "disambiguation":
        return {}
    thumb = (data.get("thumbnail") or {}).get("source")
    if not thumb:
        thumb = (data.get("originalimage") or {}).get("source")
    return {
        "image_url": thumb,
        "summary": data.get("extract"),
        "wiki_url": (data.get("content_urls") or {}).get("desktop", {}).get("page"),
        "media_source": "Wikipedia / Wikimedia Commons" if thumb else None,
    }


@lru_cache(maxsize=512)
def _lookup_gbif_media(gbif_id: int, species_name: str, scientific_name: str, fallback_idx: int = 0) -> dict:
    # Strict mode: only return photo if this exact gbif_id has StillImage media on GBIF
    occ = _fetch_json(f"https://api.gbif.org/v1/occurrence/{gbif_id}")
    gbif_img = None
    if occ:
        for m in occ.get("media") or []:
            if m.get("type") == "StillImage" and m.get("identifier"):
                gbif_img = m["identifier"]
                break

    target_name = species_name or (" ".join(scientific_name.split()[:2]) if scientific_name else "")
    wiki = _lookup_wikipedia_species(target_name)

    return {
        "image_url": gbif_img,
        "media_source": "GBIF Occurrence Media" if gbif_img else None,
        "summary": wiki.get("summary"),
        "wiki_url": wiki.get("wiki_url"),
    }


@app.get("/api/species/featured")
def featured_species(limit: int = Query(4, ge=1, le=8)):
    try:
        c = _ch_client()
        rows = c.query(
            """
            SELECT species, kingdom, family, count() AS total
            FROM fact_occurrences
            WHERE species != ''
            GROUP BY species, kingdom, family
            ORDER BY total DESC
            LIMIT {lim:UInt32}
            """,
            parameters={"lim": limit},
        ).result_rows
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"ClickHouse unavailable: {e}")

    out = []
    for sp, king, fam, total in rows:
        wiki = _lookup_wikipedia_species(sp)
        out.append({
            "species": sp,
            "kingdom": king,
            "family": fam,
            "observations": int(total),
            "image_url": wiki.get("image_url"),
            "summary": wiki.get("summary"),
        })
    return out


@app.get("/api/occurrences/{gbif_id}")
def get_occurrence_detail(gbif_id: int):
    core = None
    source_db = "clickhouse"
    try:
        c = _ch_client()
        rows = c.query(
            """
            SELECT gbif_id, scientific_name, kingdom, phylum, class_name, order_name,
                   family, genus, species, event_date, event_year, state_province,
                   basis_of_record, occurrence_status, individual_count,
                   decimal_latitude, decimal_longitude
            FROM fact_occurrences FINAL
            WHERE gbif_id = {gid:Int64}
            LIMIT 1
            """,
            parameters={"gid": gbif_id},
        ).result_rows
        if rows:
            r = rows[0]
            core = {
                "gbif_id": int(r[0]),
                "scientific_name": r[1],
                "kingdom": r[2],
                "phylum": r[3],
                "class_name": r[4],
                "order_name": r[5],
                "family": r[6],
                "genus": r[7],
                "species": r[8],
                "event_date": str(r[9]),
                "event_year": int(r[10]),
                "state_province": r[11],
                "basis_of_record": r[12],
                "occurrence_status": r[13],
                "individual_count": int(r[14]),
                "latitude": float(r[15]),
                "longitude": float(r[16]),
            }
    except Exception:
        pass

    if not core:
        raise HTTPException(status_code=404, detail="Occurrence not found")

    mongo_meta = None
    try:
        mc = _mongo_client()
        doc = mc[os.getenv("MONGO_DB", "biotrack")]["observation_metadata"].find_one(
            {"gbif_id": gbif_id}, {"_id": 0}
        )
        if doc:
            mongo_meta = doc.get("sparse_attributes", doc)
    except Exception:
        mongo_meta = None

    media = _lookup_gbif_media(
        gbif_id,
        core.get("species") or "",
        core.get("scientific_name") or "",
    )

    return {"source_core": source_db, "core": core, "mongodb_metadata": mongo_meta, "media": media}


@app.get("/api/benchmarks/summary")
def benchmark_summary():
    pg_rows = _read_csv(RESULTS_DIR / "postgres_metrics.csv")
    ch_rows = _read_csv(RESULTS_DIR / "clickhouse_metrics.csv")
    m_e1 = _read_csv(RESULTS_DIR / "mongodb_e1_bulk_load.csv")
    m_e2 = _read_csv(RESULTS_DIR / "mongodb_e2_point_lookup.csv")
    m_e3 = _read_csv(RESULTS_DIR / "mongodb_e3_filter_taxonomy_year.csv")
    m_e4 = _read_csv(RESULTS_DIR / "mongodb_e4_aggregation.csv")
    m_e5 = _read_csv(RESULTS_DIR / "mongodb_e5_spatial.csv")
    m_e7 = _read_csv(RESULTS_DIR / "mongodb_e7_resource_usage.csv")

    scale_map = {"300000": "300K", "600000": "600K", "900000": "900K"}

    # E1: Bulk Load & Append
    e1 = []
    for r in pg_rows:
        if r["kode"].startswith("E1."):
            e1.append({
                "database": "PostgreSQL",
                "scale": r["skala"],
                "mode": "Initial Bulk Load" if r["skala"] == "300K" else "Incremental Append",
                "total_time_s": float(r["total_waktu_s"]),
                "throughput_rec_s": float(r["write_throughput_rec_s"]),
            })
    for r in m_e1:
        e1.append({
            "database": "MongoDB",
            "scale": scale_map.get(r["scale"], r["scale"]),
            "mode": r["mode"],
            "total_time_s": float(r["total_time_sec"]),
            "throughput_rec_s": float(r["throughput_rec_per_sec"]),
        })
    for r in ch_rows:
        if r["kode"].startswith("E1.") and not r["kode"].endswith("_clean"):
            e1.append({
                "database": "ClickHouse",
                "scale": r["skala"],
                "mode": "Initial Bulk Load" if r["skala"] == "300K" else "Incremental Append",
                "total_time_s": float(r["total_waktu_s"]),
                "throughput_rec_s": float(r["write_throughput_rec_s"]),
            })

    # E2: Point Lookup
    e2 = []
    for r in pg_rows:
        if r["kode"].startswith("E2."):
            e2.append({
                "database": "PostgreSQL",
                "scale": r["skala"],
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
                "qps": float(r["read_throughput"]),
            })
    for r in m_e2:
        avg = float(r["avg_latency_ms"])
        e2.append({
            "database": "MongoDB",
            "scale": scale_map.get(r["scale"], r["scale"]),
            "avg_ms": avg,
            "p95_ms": float(r["p95_latency_ms"]),
            "qps": round(1000.0 / avg, 2) if avg else 0,
        })
    for r in ch_rows:
        if r["kode"].startswith("E2."):
            e2.append({
                "database": "ClickHouse",
                "scale": r["skala"],
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
                "qps": float(r["read_throughput_req_s"]),
            })

    # E3: Filter Taksonomi & Waktu
    e3 = []
    for r in pg_rows:
        if r["kode"].startswith("E3."):
            e3.append({
                "database": "PostgreSQL",
                "scale": r["skala"],
                "query": "Combined (avg)",
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
            })
    for r in m_e3:
        e3.append({
            "database": "MongoDB",
            "scale": scale_map.get(r["scale"], r["scale"]),
            "query": r["query_name"],
            "avg_ms": float(r["avg_latency_ms"]),
            "p95_ms": float(r["p95_latency_ms"]),
        })
    for r in ch_rows:
        if r["kode"].startswith("E3."):
            qname = r["skenario"].replace("Filter Taksonomi (", "").rstrip(")")
            e3.append({
                "database": "ClickHouse",
                "scale": r["skala"],
                "query": qname,
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
            })

    # E4: Agregasi Analitik
    e4 = []
    for r in pg_rows:
        if r["kode"].startswith("E4."):
            e4.append({
                "database": "PostgreSQL",
                "scale": r["skala"],
                "query": "obs_per_year_kingdom",
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
                "qps": float(r["read_throughput"]),
            })
    for r in m_e4:
        e4.append({
            "database": "MongoDB",
            "scale": scale_map.get(r["scale"], r["scale"]),
            "query": r["aggregation_name"],
            "avg_ms": float(r["avg_latency_ms"]),
            "p95_ms": float(r["p95_latency_ms"]),
            "qps": float(r["throughput_req_per_sec"]),
        })
    for r in ch_rows:
        if r["kode"].startswith("E4."):
            qname = r["skenario"].replace("Agregasi Analitik (", "").rstrip(")")
            e4.append({
                "database": "ClickHouse",
                "scale": r["skala"],
                "query": qname,
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
                "qps": float(r["read_throughput_req_s"]),
            })

    # E5: Spatial (PG vs MongoDB)
    e5 = []
    for r in pg_rows:
        if r["kode"].startswith("E5."):
            e5.append({
                "database": "PostgreSQL (PostGIS)",
                "scale": r["skala"],
                "query": "radius_50km_yogyakarta",
                "avg_ms": float(r["latency_avg_ms"]),
                "p95_ms": float(r["latency_p95_ms"]),
            })
    for r in m_e5:
        e5.append({
            "database": "MongoDB (2dsphere)",
            "scale": scale_map.get(r["scale"], r["scale"]),
            "query": r["spatial_query"],
            "avg_ms": float(r["avg_latency_ms"]),
            "p95_ms": float(r["p95_latency_ms"]),
        })

    # E7: Storage & Resource Usage
    e7 = []
    for r in pg_rows:
        if r["kode"].startswith("E7."):
            e7.append({
                "database": "PostgreSQL",
                "scale": r["skala"],
                "disk_mb": _parse_mb(r["disk"]),
                "ram_mb": _parse_mb(r["ram"]),
                "cpu": r["cpu"],
            })
    for r in m_e7:
        if r["container"].endswith("mongodb-1"):
            e7.append({
                "database": "MongoDB",
                "scale": scale_map.get(r["scale"], r["scale"]),
                "disk_mb": float(r["total_disk_mb"]),
                "ram_mb": float(r["peak_ram_mb"]),
                "cpu": f"{r['load_avg_cpu_pct']}%",
            })
    for r in ch_rows:
        if r["kode"].startswith("E7."):
            e7.append({
                "database": "ClickHouse",
                "scale": r["skala"],
                "disk_mb": float(r["disk_mb"]),
                "uncompressed_mb": float(r["uncompressed_mb"]),
                "ram_mb": _parse_mb(r["ram"]),
                "cpu": r["cpu"],
            })

    e6 = []
    e6_rows = _read_csv(RESULTS_DIR / "e6_sync_metrics.csv")
    for r in e6_rows:
        e6.append({
            "scale": r.get("skala", "1000 Event"),
            "total_waktu_s": float(r.get("total_waktu_s") or 0.0),
            "throughput_evt_s": float(r.get("write_throughput_evt_s") or 0.0),
            "p50_ms": float(r.get("sync_lag_p50_ms") or 0.0),
            "p95_ms": float(r.get("sync_lag_p95_ms") or 0.0),
            "p99_ms": float(r.get("sync_lag_p99_ms") or 0.0),
            "mismatch": int(r.get("mismatch") or 0),
        })

    return {
        "e1_bulk_load": e1,
        "e2_point_lookup": e2,
        "e3_filter_taxonomy": e3,
        "e4_aggregation": e4,
        "e5_spatial": e5,
        "e6_sync": e6,
        "e7_resource_usage": e7,
        "e8_ha_failover": _ha_results(pg_rows),
        "raw_files_present": sorted([p.name for p in RESULTS_DIR.glob("*.csv")]),
    }
