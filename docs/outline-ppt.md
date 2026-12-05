# Outline Presentasi — BioTrack: Hybrid Storage untuk Data Biodiversitas GBIF Indonesia

Total: 24 slide · Estimasi 18–22 menit + Q&A
Rasio angka: format Indonesia (titik = ribuan, koma = desimal)

---

## SLIDE 1 — Cover

**Isi slide**
- Judul: **BioTrack — Evaluasi Arsitektur Hybrid Storage untuk Data Biodiversitas Indonesia**
- Subjudul: PostgreSQL + PostGIS · MongoDB Replica Set · ClickHouse Cluster
- Progres: 900.000 record GBIF · Benchmark E1–E8 · Dashboard & API
- Nama, NIM, mata kuliah, dosen, institusi, tanggal

**Penjelasan narasi**
"Slide ini memperkenalkan proyek BioTrack: platform untuk menyimpan dan mengeksplorasi 900 ribu catatan biodiversitas Indonesia, sekaligus menjadi eksperimen komparatif tiga paradigma basis data. Pesan utama yang ingin saya sampaikan sejak awal: tidak ada satu database yang menang di semua beban kerja, sehingga saya membangun arsitektur hybrid dan mengukurnya secara terukur."

**Gambar/bukti**
- Logo/wordmark BioTrack (dari `dashboard/src/App.jsx`, brand mark daun)
- Screenshot hero dashboard (tab Home) sebagai background redup

---

## SLIDE 2 — Agenda

**Isi slide**
1. Latar belakang & tujuan
2. Dataset & arsitektur
3. Infrastruktur 3 cluster
4. ETL pipeline
5. Metodologi benchmark
6. Hasil E1–E8
7. API & dashboard
8. Sintesis, kendala, roadmap

**Penjelasan narasi**
"Alur presentasi mengikuti alur kerja proyek: dari masalah, desain, implementasi, pengukuran, sampai produk akhir. Bagian hasil adalah porsi terbesar karena di situlah klaim arsitektur dibuktikan dengan angka."

**Gambar/bukti**
- Diagram alur horizontal 8 kotak (bisa dibuat dengan shape PowerPoint)

---

## SLIDE 3 — Latar Belakang & Masalah

**Isi slide**
- GBIF Indonesia menyediakan ratusan ribu catatan occurrence dengan 40+ kolom Darwin Core
- Tiga kebutuhan berbeda menumpuk pada satu dataset:
  - Integritas relasional + query spasial → butuh RDBMS
  - Metadata observasi yang sparse & heterogen → butuh document store
  - Agregasi analitik skala besar → butuh columnar OLAP
- Memaksakan semuanya ke satu mesin → trade-off performa
- Hipotesis: **polyglot persistence** lebih efisien bila peran tiap mesin dipetakan ke pola akses

**Penjelasan narasi**
"Data GBIF bukan sekadar tabel biasa. Ada kebutuhan transaksional, kebutuhan menyimpan atribut yang tidak seragam, dan kebutuhan analitik. Kalau dipaksa satu database, kita selalu mengorbankan salah satunya. Karena itu saya menguji hipotesis bahwa pemisahan peran akan menghasilkan performa yang lebih baik di tiap beban kerja."

**Gambar/bukti**
- Contoh 1 baris data GBIF (screenshot CSV/Parquet viewer) dengan banyak kolom kosong
- Ikon tiga beban kerja: transaksi, dokumen, analitik

---

## SLIDE 4 — Tujuan & Pertanyaan Penelitian

**Isi slide**
- Tujuan:
  1. Membangun cluster lokal ter-replikasi untuk 3 mesin database
  2. Membangun ETL 900K record dari GBIF ke tiga target
  3. Mengukur kinerja lewat 8 skenario benchmark (E1–E8)
  4. Menyediakan API + dashboard sebagai bukti fungsional
- Pertanyaan:
  - Mesin mana unggul di tiap beban kerja?
  - Berapa biaya penyimpanan & resource tiap mesin?
  - Apakah replikasi & failover berjalan tanpa error?

**Penjelasan narasi**
"Empat tujuan ini juga menjadi struktur penilaian progres: infrastruktur, data, pengukuran, dan produk. Tiga pertanyaan di bawahnya adalah pertanyaan yang harus dijawab di bagian hasil."

**Gambar/bukti**
- Tabel 2 kolom: Tujuan ↔ Status (semua tercentang kecuali E6)
- `git log --oneline --graph` (9 commit) sebagai bukti progres

---

## SLIDE 5 — Dataset: GBIF Indonesia 900K

**Isi slide**
- Sumber: GBIF occurrence download (Darwin Core, tab-separated)
- Setelah cleaning: **900.000 record** unik
- Dibagi 3 batch kanonik @300.000 baris
- Format: Parquet + kompresi zstd, total ±60 MB
- Aturan cleaning:
  - `gbifID` tidak null & unik
  - `decimalLatitude` ∈ [-90, 90], `decimalLongitude` ∈ [-180, 180]
  - `scientificName` tidak kosong
  - normalisasi `event_date`, `year`, `month`, `day`

**Penjelasan narasi**
"Dataset mentah GBIF dibersihkan dengan aturan yang ketat supaya benchmark adil: hanya record dengan koordinat valid dan nama ilmiah yang dipakai, lalu duplikat gbifID dibuang. Hasilnya tepat 900 ribu baris yang dibagi rata menjadi tiga batch 300 ribu. Pembagian ini penting karena skala 300K, 600K, dan 900K adalah variabel utama eksperimen."

**Gambar/bukti**
- Screenshot folder `data/processed/` (3 file parquet + ukurannya)
- Screenshot output `etl/clean_gbif.py` ("Total data bersih yang diambil: 900,000 baris")
- Screenshot query `SELECT count() FROM fact_occurrences` = 900000

---

## SLIDE 6 — Arsitektur Hybrid Storage

**Isi slide**
- **PostgreSQL + PostGIS** → source of truth, skema 3NF, query spasial
- **MongoDB Replica Set** → metadata observasi sparse, 25+ atribut fleksibel
- **ClickHouse Cluster** → OLAP, agregasi cepat, kompresi kolumnar
- Lapisan akses: FastAPI (query router) → React dashboard
- Pola: satu dataset, tiga representasi, satu API

**Penjelasan narasi**
"Ini adalah gambar arsitektur inti. Data yang sama disimpan dalam tiga bentuk yang berbeda sesuai kekuatannya. API berperan sebagai router: analitik diarahkan ke ClickHouse, pencarian record ke PostgreSQL, dan detail metadata ke MongoDB. Dashboard di atasnya tidak perlu tahu database mana yang menjawab."

**Gambar/bukti**
- Diagram arsitektur (buat di draw.io/PowerPoint): GBIF → ETL → 3 DB → FastAPI → Dashboard
- Screenshot kartu arsitektur di tab Home dashboard

---

## SLIDE 7 — Infrastruktur: 13 Service Docker

**Isi slide**
| Kelompok | Service | Port host |
|---|---|---|
| PostgreSQL | `pg-primary`, `pg-replica` | 15432 / 15433 |
| Routing | `haproxy` | 15000 (RW), 15001 (RO), 18404 (stats) |
| MongoDB | `mongodb`, `mongodb-2`, `mongodb-3` | 37017 |
| ClickHouse | `clickhouse`, `clickhouse-2`, `clickhouse-keeper` | 18123/18124, native 19000/19001 |
| Init (one-shot) | `postgres-replication-init`, `mongodb-key`, `mongodb-init`, `clickhouse-init` | — |
- Semua port hanya bind ke `127.0.0.1`
- Resource limit per node: 2 CPU / 2 GB

**Penjelasan narasi**
"Seluruh infrastruktur berjalan lokal lewat satu file docker-compose dengan nama proyek biotrack-replicated. Ada 13 service: 8 service utama dan 5 init yang berjalan sekali lalu keluar dengan kode 0. Semua port di-bind ke localhost supaya aman, dan tiap node dibatasi 2 CPU serta 2 GB RAM agar perbandingan benchmark adil."

**Gambar/bukti**
- Screenshot `docker compose ps -a` (semua `Up`/`Exited (0)`)
- Screenshot `docker stats --no-stream`
- Highlight `docker-compose.yml` baris 1–20

---

## SLIDE 8 — PostgreSQL + PostGIS

**Isi slide**
- Skema 3NF: `taxa`, `datasets`, `occurrences`
- Partisi RANGE per `event_year` (2023, 2024, 2025, default)
- Kolom `geom GEOMETRY(Point, 4326)` GENERATED + indeks **GiST**
- Indeks: `(taxon_key, event_year)`, `event_date`, `state_province`
- Replikasi: streaming **asinkron** primary → standby
- HAProxy: jalur baca/tulis & baca-saja + halaman statistik
- Tabel `sync_outbox` & `sync_status` untuk rencana sinkronisasi (E6)

**Penjelasan narasi**
"PostgreSQL berperan sebagai sumber kebenaran. Skemanya dinormalisasi agar tidak ada duplikasi taksonomi dan dataset, lalu dipecah per tahun supaya query berbasis waktu hanya menyentuh partisi yang relevan. Untuk spasial, titik koordinat disimpan sebagai geometry SRID 4326 dan diindeks GiST. Replikasi memakai WAL streaming asinkron, dan HAProxy memisahkan jalur tulis dan baca."

**Gambar/bukti**
- Screenshot `\d+ occurrences` atau isi `database/postgres/schema.sql`
- Screenshot `SELECT application_name, state, sync_state FROM pg_stat_replication;` → `streaming | async`
- Screenshot `SELECT pg_is_in_recovery();` di replica → `t`
- Screenshot HAProxy stats `127.0.0.1:18404/stats`

---

## SLIDE 9 — MongoDB Replica Set `rs0`

**Isi slide**
- Replica set 3 node: `mongodb`, `mongodb-2`, `mongodb-3`
- Autentikasi keyfile, prioritas node pertama sebagai primary
- Koleksi `observation_metadata`
- Indeks:
  - `gbif_id` (unique) → point lookup
  - `(event_year, dataset_key)` → filter
  - `location` **2dsphere** → query spasial
- Dokumen menyimpan atribut sparse tanpa null bloat

**Penjelasan narasi**
"MongoDB dipilih karena metadata observasi tidak seragam: satu record bisa punya banyak atribut tambahan, record lain tidak. Dokumen memungkinkan field yang berbeda per record tanpa memboroskan ruang untuk nilai null. Tiga indeks yang dibuat persis memetakan tiga skenario benchmark: lookup, filter, dan spasial."

**Gambar/bukti**
- Screenshot `rs.status()` → 1 PRIMARY, 2 SECONDARY
- Screenshot `db.observation_metadata.getIndexes()`
- Screenshot satu dokumen `findOne()` yang menunjukkan `sparse_attributes`

---

## SLIDE 10 — ClickHouse Replicated Cluster

**Isi slide**
- Cluster `gbif`: **1 shard, 2 replika + 1 Keeper**
- Tabel `biotrack.fact_occurrences`
- Engine `ReplicatedReplacingMergeTree(..., record_version)`
- `PARTITION BY event_year`, `ORDER BY (kingdom, species, event_year, gbif_id)`
- `LowCardinality(String)` untuk kolom kategori → hemat disk
- Dibuat dengan `ON CLUSTER gbif` agar konsisten di dua node

**Penjelasan narasi**
"ClickHouse dirancang untuk analitik. Karena itu tabelnya didenormalisasi — taksonomi disimpan langsung di fact table — sehingga agregasi tidak perlu join. Engine ReplacingMergeTree dengan record_version memungkinkan update idempoten, sementara LowCardinality dan partisi tahunan menekan ukuran disk secara signifikan. Ini yang nanti terlihat di hasil E7."

**Gambar/bukti**
- Screenshot `SELECT * FROM system.clusters`
- Screenshot `SHOW CREATE TABLE biotrack.fact_occurrences`
- Screenshot `SELECT count() FROM fact_occurrences` di node 1 dan node 2 (angkanya sama)

---

## SLIDE 11 — ETL Pipeline (Polars → 3 Target)

**Isi slide**
- `etl/clean_gbif.py`
  - `scan_csv(separator="\t")` lazy + `infer_schema_length=10000`
  - filter validitas, `unique(subset=["gbifID"])`
  - `collect(engine="streaming")` → 3 Parquet zstd
- Loader terpisah per target:
  - `load_postgres.py` → batch insert ke tabel 3NF
  - `load_mongodb.py` → `UpdateOne` upsert, chunk 5.000
  - `load_clickhouse.py` → chunk 50.000
- Verifikasi jumlah baris tiap target = 300K / 600K / 900K

**Penjelasan narasi**
"ETL memakai Polars karena pemrosesan lazy dan streaming membuat 900 ribu baris tetap ringan di memori. Cleaning dan konversi tipe dilakukan sekali, lalu output Parquet yang sama dipakai oleh ketiga loader. Dengan begitu, perbedaan performa yang kita ukur benar-benar berasal dari database, bukan dari cara parsing file."

**Gambar/bukti**
- Screenshot terminal menjalankan `python etl/clean_gbif.py`
- Screenshot `python etl/load_clickhouse.py` (log per batch + waktu)
- Struktur folder `etl/` di file explorer

---

## SLIDE 12 — Metodologi Benchmark E1–E8

**Isi slide**
| Kode | Skenario | Metrik utama |
|---|---|---|
| E1 | Bulk load & append | waktu total, throughput rec/s |
| E2 | Point lookup by `gbif_id` | avg & p95 latency |
| E3 | Filter taksonomi + tahun | avg & p95 latency |
| E4 | Agregasi analitik | avg latency, QPS |
| E5 | Spatial radius / bbox | avg latency |
| E6 | Incremental sync 1K event | sync lag, mismatch |
| E7 | Storage & resource | disk, RAM, CPU |
| E8 | HA & failover | failover time, error rate |
- Skala seragam: **300K, 600K, 900K**
- Sumber angka: CSV di `benchmark/results/`
- Correctness dicek dengan membandingkan jumlah baris hasil

**Penjelasan narasi**
"Delapan skenario ini sengaja dibuat agar tiap kekuatan database punya panggungnya sendiri. Agar adil, ketiganya diuji pada tiga skala yang sama dan correctness selalu diverifikasi — bukan hanya cepat, tetapi hasilnya juga benar. Semua angka mentah tersimpan sebagai CSV sehingga bisa diaudit."

**Gambar/bukti**
- Screenshot isi folder `benchmark/results/` (8 CSV)
- Screenshot salah satu CSV di Excel/VS Code

---

## SLIDE 13 — Hasil E1: Bulk Load & Append

**Isi slide**
- Throughput tulis (record/detik)

| Skala | PostgreSQL | MongoDB | ClickHouse |
|---|---|---|---|
| 300K | 3.589 | 1.875 | **18.722** |
| 600K | 2.830 | 1.754 | **41.231** |
| 900K | 3.581 | 1.600 | **38.911** |

- Waktu muat 900K: PostgreSQL 251,3 s · MongoDB 187,5 s · ClickHouse **22,0 s**
- ClickHouse 10–25× lebih cepat; selisih melebar seiring skala
- MongoDB throughput menurun saat data bertambah

**Penjelasan narasi**
"E1 menunjukkan pola yang paling tajam. ClickHouse mencapai hampir 39 ribu record per detik pada 900 ribu baris, sementara PostgreSQL dan MongoDB berada di kisaran 1.600–3.600. Artinya memuat dataset yang sama butuh 22 detik di ClickHouse versus lebih dari tiga menit di PostgreSQL. Ini konsekuensi langsung dari penulisan kolumnar dan batch."

**Gambar/bukti**
- Grafik batang E1 dari dashboard (tab Benchmark → E1 Load)
- Screenshot 3 baris E1 di `postgres_metrics.csv`, `mongodb_e1_bulk_load.csv`, `clickhouse_metrics.csv`

---

## SLIDE 14 — Hasil E2: Point Lookup

**Isi slide**
- Average latency (ms) lookup satu record by `gbif_id`

| Skala | PostgreSQL | MongoDB | ClickHouse |
|---|---|---|---|
| 300K | **2,25** | 2,76 | 12,30 |
| 600K | **2,42** | 4,17 | 64,01 |
| 900K | 14,06 | **3,55** | 104,85 |

- MongoDB paling stabil (2,8–4,2 ms)
- PostgreSQL unggul di 300K–600K, lalu naik di 900K
- ClickHouse memburuk 8× seiring skala → bukan mesin untuk lookup tunggal

**Penjelasan narasi**
"Kebalikan dari E1. Untuk mengambil satu record, row store menang. MongoDB paling konsisten karena indeks unik pada gbif_id; PostgreSQL sangat cepat di skala kecil tetapi melonjak di 900 ribu; ClickHouse justru paling lambat dan degradasinya tajam karena harus memindai granula kolumnar. Ini bukti bahwa OLAP dan OLTP tidak bisa saling menggantikan."

**Gambar/bukti**
- Grafik garis E2 dari dashboard
- Screenshot `mongodb_e2_point_lookup.csv`

---

## SLIDE 15 — Hasil E3: Filter Taksonomi & Tahun

**Isi slide**
- Average latency (ms), query gabungan kingdom/family + rentang tahun

| Skala | PostgreSQL | MongoDB | ClickHouse |
|---|---|---|---|
| 300K | **11,3** | 27,6 | 16,6 |
| 600K | **13,6** | 217,4 | 16,1 |
| 900K | 55,3 | 342,0 | **18,5** |

- PostgreSQL unggul di skala menengah, degradasi di 900K
- MongoDB paling sensitif terhadap pertumbuhan data (12×)
- ClickHouse paling stabil (< 25 ms) di semua skala
- Correctness MongoDB: `row_match = True` di semua query

**Penjelasan narasi**
"Filter taksonomi adalah pola akses yang paling realistis untuk aplikasi biodiversity. Di sini terlihat tiga karakter berbeda: PostgreSQL bagus sampai 600 ribu tapi mulai melambat; MongoDB naik drastis karena selectivity filter terhadap dokumen; ClickHouse hampir tidak terpengaruh skala karena pruning partisi dan urutan kolom. Untuk dashboard yang sering memfilter, ClickHouse lebih dapat diprediksi."

**Gambar/bukti**
- Screenshot 3 varian query E3 di `clickhouse_metrics.csv`
- Screenshot `row_match=True` di `mongodb_e3_filter_taxonomy_year.csv`

---

## SLIDE 16 — Hasil E4: Agregasi Analitik

**Isi slide**
- Average latency (ms) `obs_per_year` (group by tahun)

| Skala | PostgreSQL | MongoDB | ClickHouse |
|---|---|---|---|
| 300K | 144,4 | 112,8 | **8,42** |
| 600K | 999,9 | 439,3 | **7,92** |
| 900K | 930,0 | 500,9 | **7,73** |

- ClickHouse **stabil ~8 ms** di semua skala
- Pada 900K: ClickHouse ±120× lebih cepat dari PostgreSQL
- Query lain (top-20 taksonomi, per provinsi) tetap 8–56 ms
- MongoDB `obs_per_taxonomy_top20` = 900,6 ms pada 900K

**Penjelasan narasi**
"Inilah beban kerja yang menjadi alasan utama keberadaan ClickHouse. Mengelompokkan 900 ribu record per tahun hanya butuh 7,7 milidetik, sementara PostgreSQL butuh hampir satu detik dan MongoDB setengah detik. Karena dashboard analitik memanggil query ini berkali-kali, selisih dua orde magnitudo ini sangat terasa di pengalaman pengguna."

**Gambar/bukti**
- Grafik batang E4 dari dashboard
- Screenshot dashboard tab Analytics (tren tahunan & top provinsi) — ini bukti query live, bukan mock

---

## SLIDE 17 — Hasil E5: Spatial Query

**Isi slide**
- Radius 50 km Yogyakarta, average latency (ms)

| Skala | PostgreSQL (PostGIS/GiST) | MongoDB (2dsphere) |
|---|---|---|
| 300K | 3.765,3 | **77,6** |
| 600K | 4.755,5 | 545,4 |
| 900K | 2.798,8 | 949,7 |

- MongoDB unggul jauh di skenario ini
- Angka PostGIS **anomali**: 900K lebih cepat dari 300K → indikasi masalah query plan/index, bukan karakteristik mesin
- Perlu investigasi ulang: `EXPLAIN (ANALYZE, BUFFERS)` untuk memastikan GiST benar-benar terpakai

**Penjelasan narasi**
"Saya laporkan apa adanya: di pengukuran ini MongoDB jauh lebih cepat untuk radius spatial. Namun angka PostGIS tidak monoton terhadap skala — 300 ribu justru lebih lambat dari 900 ribu. Pola seperti ini menandakan ada faktor lain, kemungkinan query plan tidak memakai indeks GiST atau pengaruh cache. Jadi saya tidak menyimpulkan PostGIS kalah; saya menandainya sebagai temuan yang harus diverifikasi ulang."

**Gambar/bukti**
- Grafik E5 dari dashboard (PostGIS vs MongoDB)
- Screenshot `EXPLAIN (ANALYZE, BUFFERS)` query radius
- Screenshot `mongodb_e5_spatial.csv` (3 jenis query: 2 radius + 1 bbox)

---

## SLIDE 18 — Hasil E7: Storage & Resource

**Isi slide**
- Disk terpakai (MB)

| Skala | PostgreSQL | MongoDB | ClickHouse |
|---|---|---|---|
| 300K | 110 | 133,0 | **8,1** |
| 600K | 196 | 282,5 | **15,7** |
| 900K | 277 | 339,0 | **23,4** |

- ClickHouse ±14× lebih hemat dari MongoDB (900K)
- Kompresi CH: 76,8 MB mentah → 23,4 MB di disk (±3,3×)
- RAM: PostgreSQL 302–418 MiB · MongoDB 504–609 MB · ClickHouse 549–674 MiB
- Trade-off: ClickHouse hemat disk, tapi butuh RAM lebih besar

**Penjelasan narasi**
"Penyimpanan adalah kejutan kedua. Untuk 900 ribu record, ClickHouse hanya memakai 23 MB karena kompresi per kolom, sedangkan MongoDB hampir 340 MB dan PostgreSQL 277 MB. Tapi ini bukan gratis: ClickHouse memakai RAM paling besar untuk cache dan query. Jadi keputusan arsitektur harus melihat keduanya — disk murah, RAM mahal."

**Gambar/bukti**
- Grafik batang E7 dari dashboard
- Screenshot `dl`/`du` ukuran volume Docker
- Screenshot tabel resource di `mongodb_e7_resource_usage.csv`

---

## SLIDE 19 — Hasil E8: High Availability & Failover

**Isi slide**
- Skenario: primary PostgreSQL dihentikan saat pembacaan berjalan
- Hasil:

| Skala | Failover time | Error rate | Avg latency | P95 |
|---|---|---|---|---|
| 300K | 3,80 s | **0,0%** | 1.449 ms | 2.200 ms |
| 600K | 4,90 s | **0,0%** | 1.477 ms | 2.196 ms |
| 900K | 3,75 s | **0,0%** | 1.464 ms | 2.208 ms |

- HAProxy mengalihkan trafik baca ke standby dalam ±4 detik
- Tidak ada request gagal selama transisi
- Catatan: replikasi **asinkron**, belum ada failover otomatis untuk tulis

**Penjelasan narasi**
"Selain cepat, sistem harus tetap hidup. Saat primary dimatikan, HAProxy memindahkan trafik baca ke replica dalam sekitar empat detik dan error rate tetap nol. Latency selama transisi naik ke sekitar 1,4 detik, lalu normal kembali. Yang perlu jujur disebut: replikasi bersifat asinkron dan belum ada failover otomatis, jadi transaksi yang belum tersalin berpotensi hilang."

**Gambar/bukti**
- Screenshot tabel E8 di dashboard
- Screenshot HAProxy stats sebelum/sesudah primary dimatikan
- Screenshot log `docker stop pg-primary` + query tetap berhasil

---

## SLIDE 20 — E6: Incremental Sync (Status & Rencana)

**Isi slide**
- Desain sudah siap: `sync_outbox` (INSERT/UPDATE/DELETE + payload JSONB) dan `sync_status` (target, lag, attempts, error)
- Indeks parsial `idx_outbox_pending` untuk polling efisien
- Status: **belum dieksekusi** — `E6.1` pada CSV masih kosong
- Rencana: 1.000 event sintetis → ukur `sync_lag_ms`, mismatch, retry

**Penjelasan narasi**
"Saya sengaja menampilkan bagian yang belum selesai. Skema outbox dan tabel audit sudah dibuat, tetapi pengukuran E6 belum dijalankan sehingga tidak ada angka yang bisa diklaim. Ini posisi progres yang sebenarnya, dan menjadi salah satu item pertama di roadmap."

**Gambar/bukti**
- Screenshot `database/postgres/schema.sql` baris `sync_outbox` & `sync_status`
- Screenshot baris `E6.1` kosong di `postgres_metrics.csv`

---

## SLIDE 21 — API & Dashboard

**Isi slide**
- FastAPI (`app/api.py`), 8 endpoint:
  - `/health` — status ketiga cluster + jumlah record
  - `/api/analytics/annual|taxonomy|provinces` — live OLAP ClickHouse
  - `/api/occurrences`, `/api/occurrences/{gbif_id}` — hybrid lookup (CH + MongoDB)
  - `/api/species/featured` — enrichment Wikipedia/GBIF
  - `/api/benchmarks/summary` — agregasi CSV benchmark
- React + Vite + Recharts, 5 tab: Home, Benchmark, Analytics, Explorer, Health
- Dokumentasi otomatis di `/docs`

**Penjelasan narasi**
"Dashboard ini bukan mockup. Semua grafik benchmark dibaca dari CSV hasil pengukuran, sedangkan grafik analitik dan jumlah record diambil langsung dari cluster yang berjalan. Endpoint detail melakukan hybrid lookup: data inti dari ClickHouse, metadata dari MongoDB, lalu foto spesies dari GBIF atau Wikipedia. Jadi ini sekaligus bukti bahwa arsitektur hybrid bisa dipakai aplikasi nyata."

**Gambar/bukti**
- Screenshot `/docs` (Swagger UI)
- Screenshot tab Benchmark, Analytics, Explorer (modal detail), dan Cluster Health
- Screenshot `/health` response JSON

---

## SLIDE 22 — Sintesis: Pemetaan Beban Kerja → Mesin

**Isi slide**

| Beban kerja | Pemenang | Bukti |
|---|---|---|
| Bulk ingest | **ClickHouse** | 38.911 rec/s (E1) |
| Point lookup | **PostgreSQL / MongoDB** | 2,3–3,6 ms (E2) |
| Filter taksonomi | **ClickHouse** (stabil) | < 25 ms (E3) |
| Agregasi OLAP | **ClickHouse** | 7,7 ms (E4) |
| Spatial | **MongoDB** (PostGIS perlu verifikasi) | 78–950 ms (E5) |
| Hemat disk | **ClickHouse** | 23 MB (E7) |
| Ketersediaan baca | **PostgreSQL + HAProxy** | 0% error (E8) |

- Kesimpulan: **tidak ada pemenang tunggal** → hybrid justified
- Rekomendasi: ClickHouse untuk analitik, PostgreSQL untuk integritas & spasial terverifikasi, MongoDB untuk metadata fleksibel

**Penjelasan narasi**
"Jika harus merangkum seluruh eksperimen dalam satu slide, inilah dia. ClickHouse menang di ingest, filter, agregasi, dan efisiensi disk. PostgreSQL dan MongoDB menang di lookup. MongoDB menang di spatial pada pengukuran ini. Karena itu kesimpulannya bukan 'database X terbaik', melainkan 'pemetaan beban kerja ke mesin yang tepat'. Itulah nilai dari arsitektur hybrid."

**Gambar/bukti**
- Tabel ringkasan (buat native di PowerPoint agar mudah dibaca)
- 4 KPI card dari hero dashboard: 40.929 rec/s, 3,55 ms, 7,73 ms, 23,44 MB

---

## SLIDE 23 — Kendala & Lessons Learned

**Isi slide**
- Teknis
  - Anomali E5 PostGIS → perlu `EXPLAIN ANALYZE`, kemungkinan indeks belum optimal
  - E6 belum terukur
  - Degradasi PostgreSQL di E2/E3 pada 900K (bloat/plan)
- Proses
  - Dataset mentah tidak ikut di repo (hanya Parquet hasil)
  - Benchmark manual → rawan variasi cache/background load
- Pelajaran
  - Ukur correctness, bukan hanya latency
  - Catat resource & versi agar hasil reproducible
  - Laporkan anomali apa adanya, jangan disembunyikan

**Penjelasan narasi**
"Bagian ini penting untuk kredibilitas. Saya tidak mengklaim semua sudah sempurna. Ada satu hasil yang anomalik dan saya tandai untuk diverifikasi, satu skenario yang belum jalan, dan beberapa keterbatasan metodologi seperti pengaruh cache. Justru dengan menyebut ini, angka yang lain menjadi lebih dapat dipercaya."

**Gambar/bukti**
- Screenshot issue/TODO di repo (atau buat daftar)
- Screenshot `git log` yang menunjukkan iterasi perbaikan

---

## SLIDE 24 — Roadmap & Penutup

**Isi slide**
- Jangka pendek
  1. Jalankan E6 (1K event) + isi `sync_status`
  2. Verifikasi ulang E5 dengan `EXPLAIN (ANALYZE, BUFFERS)`
  3. Ulangi E2/E3 900K dengan `VACUUM ANALYZE` / tuning
- Jangka menengah
  4. Uji beban konkuren (mis. 50–100 client)
  5. Automasi benchmark → satu perintah, output CSV + grafik
  6. Failover otomatis (Patroni / repmgr)
- Penutup: "Right tool for the right workload."
- Q&A

**Penjelasan narasi**
"Ke depan, prioritasnya adalah menutup celah pengukuran: menyelesaikan E6, memverifikasi anomali spasial, dan mengulang uji 900 ribu dengan tuning. Setelah itu baru menaikkan tingkat kesulitan ke beban konkuren dan failover otomatis. Pesan penutupnya sederhana: arsitektur hybrid bukan soal memilih database terbaik, tapi menempatkan beban kerja yang tepat pada mesin yang tepat."

**Gambar/bukti**
- Roadmap timeline (shape PowerPoint)
- Screenshot dashboard Home full-page sebagai penutup visual

---

# Lampiran: Cara Mengambil Bukti (Screenshot Checklist)

| Bukti | Perintah / Lokasi |
|---|---|
| Semua container hidup | `docker compose ps -a` |
| Replikasi PG | `psql -h 127.0.0.1 -p 15432 -U $POSTGRES_USER -d $POSTGRES_DB -c "SELECT application_name,state,sync_state FROM pg_stat_replication;"` |
| Standby mode | `psql -h 127.0.0.1 -p 15433 ... -c "SELECT pg_is_in_recovery();"` |
| Mongo replica set | `mongosh "mongodb://...@127.0.0.1:37017/?authSource=admin&directConnection=true" --eval "rs.status()"` |
| Mongo index | `--eval "db.getSiblingDB('biotrack').observation_metadata.getIndexes()"` |
| ClickHouse cluster | `curl "http://127.0.0.1:18123/?query=SELECT+*+FROM+system.clusters" --user ...` |
| Jumlah record | `SELECT count() FROM fact_occurrences` (CH) / `SELECT count(*) FROM occurrences` (PG) |
| HAProxy stats | buka `http://127.0.0.1:18404/stats` |
| CSV benchmark | `benchmark/results/*.csv` |
| Dashboard | `dashboard/` (dev) atau `dashboard/dist/` |
| API docs | `http://127.0.0.1:8000/docs` |
