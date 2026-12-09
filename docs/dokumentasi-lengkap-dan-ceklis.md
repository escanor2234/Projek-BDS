# Dokumentasi Lengkap & Checklist Proyek — BioTrack Hybrid Storage

> **Judul Proyek:** *Implementasi dan Evaluasi Arsitektur Hybrid Storage dengan Mekanisme High Availability untuk Pengelolaan Data Biodiversitas Indonesia*  
> **Dataset:** GBIF Occurrence Indonesia (`datasets/gbif_indonesia.csv` → 900.000 baris bersih dalam 3 batch Parquet @300K)

---

## 1. Arsitektur & Pipeline End-to-End

1. **ETL & Canonical Snapshots (`etl/clean_gbif.py`)**
   - Menggunakan **Polars** (lazy/streaming) untuk membersihkan `datasets/gbif_indonesia.csv` (deduplikasi `gbifID`, validasi koordinat WGS84, drop null taksonomi, parsing `eventDate`).
   - Output: 3 file Parquet canonical di `data/processed/` (`batch_1_300k.parquet`, `batch_2_300k.parquet`, `batch_3_300k.parquet`).

2. **Hybrid Storage Layer (`docker-compose.yml`)**
   - **PostgreSQL + PostGIS (Source of Truth + HA)**:
     - Skema 3NF (`taxa`, `datasets`, `occurrences` terpartisi tahun `2023–2025` + indeks `GiST` & `idx_occ_geog_gist`).
     - Tabel `occurrence_raw` (*Bronze/Raw Layer*) menyimpan seluruh 50 kolom mentah dalam `JSONB` + `payload_hash` untuk rekonstruksi 100% data awal (`etl/verify_reconstruction.py`).
     - High Availability: `pg-primary` + `pg-replica` (Streaming WAL) + `haproxy` (`:15000` RW, `:15001` RO, `:15002` Any).
   - **MongoDB (Document Store + HA)**:
     - 3-node Replica Set (`rs0`: `mongodb`, `mongodb-2`, `mongodb-3`).
     - Collection `observation_metadata` (JSON *sparse* + indeks unik `gbif_id` + `2dsphere` + compound index).
   - **ClickHouse (Columnar OLAP + HA)**:
     - 2-node Cluster (`clickhouse`, `clickhouse-2`) + `clickhouse-keeper`.
     - Tabel `fact_occurrences` (`ReplicatedReplacingMergeTree`, `LowCardinality(String)`, `PARTITION BY event_year`).

3. **Sinkronisasi Transactional Outbox (`sync/worker.py`)**
   - Arsitektur **Hub-and-Spoke** (Polling-based CDC): membaca antrean `PENDING` dari `sync_outbox` PostgreSQL menggunakan `FOR UPDATE SKIP LOCKED`, lalu melakukan *fan-out* idempotent ke MongoDB (`upsert`) dan ClickHouse (`micro-batch insert`), serta mencatat `sync_lag_ms` dan `attempts` di `sync_status`.

4. **Serving & Dashboard (`app/api.py`, `dashboard/src/App.jsx`)**
   - **FastAPI** sebagai *query router* yang menghubungkan PostgreSQL, MongoDB, ClickHouse, dan membaca seluruh hasil benchmark CSV.
   - **React + Recharts Dashboard** menampilkan tab **Home**, **Benchmark E1–E8** (terurut E1 → E8 dengan satuan jelas), **Analytics**, **Explorer**, dan **Cluster Health**.

---

## 2. Ringkasan Implementasi & Perbaikan Terakhir

- **Rekonstruksi Data Awal**: Penambahan `occurrence_raw` di `database/postgres/schema.sql` dan `etl/verify_reconstruction.py` membuktikan data ternormalisasi dapat dikembalikan 100% ke data mentah via `gbif_id`.
- **Perbaikan Anomali Spasial E5 PostGIS**: Melalui `EXPLAIN (ANALYZE, BUFFERS)`, ditemukan query `ST_DWithin(geom::geography, ...)` sebelumnya tidak memakai indeks `GiST` (*Parallel Seq Scan*, `1.579 ms`). Setelah menambahkan `idx_occ_geog_gist ON occurrences USING GIST ((geom::geography))`, waktu eksekusi turun **14x** menjadi **`113,9 ms`** (*Bitmap Index Scan*).
- **Uji HA & Downtime Bervariasi (`benchmark/run_ha_postgres.py`)**: Menguji `10s`, `20s`, dan `30s` downtime (3x ulangan) dengan metrik **`p50`, `p95`, `p99`**, serta **1x `INSERT` saat downtime** (`FAILED_AS_EXPECTED` saat primary mati, `SUCCESS` & tereplikasi saat `recovery_write`).
- **Uji Incremental Sync E6 (`benchmark/run_e6_sync.py`)**: Menguji 1.000 event melalui `sync_outbox` → MongoDB & ClickHouse (`benchmark/results/e6_sync_metrics.csv`).
- **Pembaruan Dashboard (`app/api.py`, `dashboard/src/App.jsx`)**: Panel benchmark dipisah dan diurutkan **E1 → E8**, satuan (`rec/s`, `ms`) ditambahkan di tooltip, dan tabel E8 membaca `postgres_ha_downtime_metrics.csv` (`p50`, `p95`, `p99`, ulangan, skala, downtime).

---

## 3. Checklist Kelengkapan Proyek

### Infrastruktur & Skema
- [x] `docker-compose.yml` menjalankan PostgreSQL (Primary + Replica + HAProxy), MongoDB (`rs0` 3 node), ClickHouse (2 node + Keeper).
- [x] Skema PostgreSQL 3NF + Partisi Tahunan + GiST + `occurrence_raw` + `sync_outbox` (`database/postgres/schema.sql`).
- [x] Skema MongoDB (`database/mongodb/indexes.js`) & ClickHouse (`database/clickhouse/schema.sql`).
- [x] Verifikasi rekonstruksi data mentah (`etl/verify_reconstruction.py`).

### Eksperimen & Benchmark (E1 – E8)
- [x] **E1** (Bulk Load & Append 300K, 600K, 900K) — PostgreSQL, MongoDB, ClickHouse.
- [x] **E2** (Point Lookup `gbif_id`) — PostgreSQL, MongoDB, ClickHouse.
- [x] **E3** (Filter Taksonomi & Tahun) — PostgreSQL, MongoDB, ClickHouse.
- [x] **E4** (Agregasi Analitik OLAP) — PostgreSQL, MongoDB, ClickHouse.
- [x] **E5** (Spatial Filter 50 km) — PostGIS (`EXPLAIN ANALYZE` terverifikasi) vs MongoDB `2dsphere`.
- [x] **E6** (Incremental Sync 1.000 event via `sync_outbox`) — `sync/worker.py` & `benchmark/run_e6_sync.py`.
- [x] **E7** (Resource Usage: Disk, RAM, CPU, Disk I/O) — PostgreSQL, MongoDB, ClickHouse.
- [x] **E8** (HA & Failover: `p50/p95/p99`, downtime `10s/20s/30s`, 1x write saat downtime) — `postgres_ha_downtime_metrics.csv`.

### Aplikasi & Dokumentasi
- [x] FastAPI Query Router (`app/api.py`) berjalan & terhubung ke 3 database.
- [x] React Dashboard (`dashboard/`) menampilkan Home, Benchmark E1–E8, Analytics, Explorer, Cluster Health.
- [x] Seluruh hasil benchmark tersimpan di `benchmark/results/*.csv`.

---

## 4. Batasan yang Didokumentasikan (Untuk BAB V / Presentasi)
1. **HA Write Failover**: HAProxy saat ini menjamin *read availability* (`0%` error saat primary mati), sedangkan operasi tulis (*write*) tetap tertolak selama primary mati karena belum menggunakan *auto-promote* (seperti Patroni).
2. **Kondisi Target Uji E6**: Pengujian 1.000 event E6 dijalankan pada kondisi target MongoDB & ClickHouse baru diinisialisasi (`0 mismatch`).
3. **Konkurensi**: Pengujian benchmark dilakukan berurutan (*single-client*), belum mencakup beban 50–100 client konkuren secara bersamaan.
