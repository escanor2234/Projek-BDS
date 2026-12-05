# Outline PPT — Bagian Orang 3 (Versi Singkat, 4 Slide)

ClickHouse Cluster · FastAPI Query Router · Dashboard

---

## SLIDE 1 — Peran & Lingkup Kerja

**Isi slide**
- **Orang 3: ClickHouse + FastAPI + Dashboard**
- Lingkup:
  1. Menyalakan `clickhouse`, `clickhouse-2`, `clickhouse-keeper`
  2. Load Parquet → benchmark E1, E2, E3, E4, E7
  3. Bangun `app/api.py` + dashboard
- Integrasi: terima Parquet dari Orang 1 → kirim CSV ke `benchmark/results/` → tampilkan hasil Orang 1, 2, 3

**Penjelasan narasi**
"Saya di ujung rantai: menerima Parquet yang sama dari Orang 1, membangun cluster ClickHouse, mengukur performanya, lalu menyatukan semua hasil benchmark ke dalam satu dashboard."

**Gambar/bukti**
- Diagram 3 lane (Orang 1/2/3) dengan 2 titik integrasi
- `git log --oneline` (9 commit)

---

## SLIDE 2 — Cluster ClickHouse & Ingest (E1)

**Isi slide**
- Topologi: **1 shard · 2 replika · 1 Keeper** (cluster `gbif`), port `18123`/`18124`
- Tabel `fact_occurrences`: `ReplicatedReplacingMergeTree`, `PARTITION BY event_year`, `ORDER BY (kingdom, species, event_year, gbif_id)`
- Loader `etl/load_clickhouse.py`, chunk 50.000 baris, Parquet zstd dari Orang 1
- **E1 hasil:**

| Skala | Waktu | Throughput |
|---|---|---|
| 300K (initial) | 16,02 s | 18.722 rec/s |
| 600K (append) | 7,28 s | 41.231 rec/s |
| 900K (append) | 7,71 s | **38.911 rec/s** |

**Penjelasan narasi**
"Cluster dua replika dengan satu Keeper. Skema sengaja didenormalisasi dan dipartisi per tahun agar filter dan agregasi cepat. Hasil E1: 900 ribu record termuat dalam 7,7 detik atau hampir 39 ribu record per detik — sekitar 10–25 kali lebih cepat dari PostgreSQL dan MongoDB pada volume yang sama."

**Gambar/bukti**
- `docker compose ps` (3 container + init `Exited 0`)
- `SHOW CREATE TABLE biotrack.fact_occurrences`
- 3 baris E1 di `clickhouse_metrics.csv`

---

## SLIDE 3 — Hasil Benchmark E2 · E3 · E4 · E7

**Isi slide**
| Skenario | 300K | 600K | 900K |
|---|---|---|---|
| E2 Point lookup | 12,30 ms | 64,01 ms | 104,85 ms |
| E3 Filter taksonomi | 16,61 ms | 16,10 ms | 18,55 ms |
| E4 Agregasi `obs_per_year` | 8,42 ms | 7,92 ms | **7,73 ms** |
| E7 Disk | 8,14 MB | 15,69 MB | **23,44 MB** |

- E2 melambat 8,5× → karakteristik columnar, bukan bug
- E3 & E4 **stabil** meski data 3× lipat
- E7 paling hemat disk (vs MongoDB 339 MB, PostgreSQL 277 MB), tapi RAM tertinggi (674 MiB)

**Penjelasan narasi**
"Empat skenario menunjukkan karakter ClickHouse dengan jelas. Point lookup justru melemah seiring skala — itu wajar karena bukan row store. Tapi filter dan agregasi hampir datar, dan agregasi 900 ribu record hanya 7,7 ms, sekitar 120 kali lebih cepat dari PostgreSQL. Disk hanya 23 MB, dengan trade-off RAM lebih besar."

**Gambar/bukti**
- Grafik E2/E4/E7 di dashboard
- Screenshot `clickhouse_metrics.csv`

---

## SLIDE 4 — API, Dashboard & Integrasi

**Isi slide**
- **FastAPI `app/api.py`**, 8 endpoint: `/health`, `/api/analytics/*`, `/api/occurrences*`, `/api/species/featured`, `/api/benchmarks/summary`
- **Dashboard**, 5 tab: Home · Benchmark E1–E8 · Analytics · Explorer · Health
  - Analytics & Health = query live ke cluster
  - Benchmark = membaca CSV hasil 3 orang
- **Integrasi:** CSV Orang 1/2/3 disatukan di `benchmark/results/`, dinormalkan (`300000`→`300K`, `"548.7MiB"`→MB) lalu ditampilkan
- Catatan: pembagian menyebut Streamlit; implementasi repo memakai React + Vite (fungsi sama)

**Penjelasan narasi**
"API berperan sebagai router: analitik ke ClickHouse, detail record ke MongoDB, dan benchmark membaca CSV ketiga orang. Titik integrasi akhir bukan sekadar copy file — skema CSV tiap orang berbeda, jadi saya menormalkan skala dan satuan di API. Dashboard adalah bukti bahwa ketiga mesin bisa bekerja dalam satu sistem."

**Gambar/bukti**
- `/docs` Swagger + response `/health`
- Screenshot tab Benchmark & Analytics
- Isi folder `benchmark/results/` (8 CSV)
