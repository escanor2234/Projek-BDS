# Revisi Reviewer — Rekonstruksi Data & Uji HA

Tanggal: 5 Desember 2026  
Branch: `fix/schema-raw-and-ha`  
Status: **analisis + rencana perbaikan** (belum mengubah kode/schema)

---

## 0. Ringkasan

| Masukan reviewer | Status di repo | Kesimpulan |
|---|---|---|
| Skema PostgreSQL "misah-misah" tidak bisa kembali ke data awal | Sudah ada `occurrence_raw` + `verify_reconstruction.py` (Tahap 2) | **Sebagian sudah dijawab**, tetapi buktinya masih sampel dan ada beberapa titik loss yang belum ditutup |
| Tambahkan `gbif_id` di PostGIS | `occurrences.gbif_id` **sudah ada** dan menjadi bagian primary key | Secara teknis sudah; yang perlu diperjelas adalah peran `gbif_id` sebagai join key, bukan menambah kolom lagi |
| HAProxy diuji p50/p95/p99, downtime 10/20/30 detik, 1 perubahan data | Script sudah menyebut p50/p95/p99 dan 10/20/30 detik | **Belum valid**: script masih konek langsung ke 15432/15433, bukan HAProxy; sampel sedikit; p99 tidak ada; write probe bukan ke tabel inti; tidak ada verifikasi setelah recovery |

Inti jawaban: **skema ternormalisasi tidak dirancang untuk menyimpan ulang seluruh data mentah**. Yang menjamin "kembali ke data awal" adalah **raw layer + lineage + audit**, bukan normalisasi itu sendiri. Arah desain sekarang sudah benar, tinggal dilengkapi.

---

## 1. Skema PostgreSQL/PostGIS — "tidak bisa kembali ke data awal"

### 1.1 Klarifikasi istilah

- Di proyek ini **PostGIS bukan database terpisah**. PostGIS adalah extension di PostgreSQL yang sama (`CREATE EXTENSION postgis`).
- Tabel `occurrences` sudah punya `gbif_id`:

```sql
-- database/postgres/schema.sql:31-49
CREATE TABLE occurrences (
    gbif_id BIGINT NOT NULL,
    taxon_key TEXT NOT NULL REFERENCES taxa(taxon_key),
    ...
    geom GEOMETRY(Point, 4326) GENERATED ALWAYS AS (...) STORED,
    PRIMARY KEY (gbif_id, event_year)
) PARTITION BY RANGE (event_year);
```

Jadi permintaan "tambahkan `gbif_id` di PostGIS" **sudah terpenuhi**. Yang belum tentu dipahami reviewer: `gbif_id` adalah kunci join ke raw layer, bukan jaminan rekonstruksi penuh.

### 1.2 Prinsip yang benar: bronze + silver + lineage

Skema 3NF (`taxa`, `datasets`, `occurrences`) adalah **silver layer**: data yang sudah dimodelkan untuk query. Ia memang membuang redundansi dan sebagian field. Yang membuatnya bisa kembali ke data awal adalah **bronze layer**:

```sql
-- database/postgres/schema.sql:69-76
CREATE TABLE occurrence_raw (
    gbif_id      BIGINT PRIMARY KEY,
    payload      JSONB NOT NULL,      -- 55 kolom sumber, utuh
    source_file  TEXT NOT NULL,
    source_row   INTEGER,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_hash TEXT NOT NULL
);
```

Ini pola yang benar dan sudah dipilih di Tahap 1. Jadi jawaban ke reviewer:

> "Normalisasi tidak menyimpan ulang seluruh 55 field; itu by design. Rekonstruksi dijamin oleh `occurrence_raw` yang menyimpan payload utuh + `source_file`/`source_row`/`payload_hash`, lalu diuji dengan `verify_reconstruction.py`."

### 1.3 Bukti yang sudah ada

Dari `docs/tahap-2-catatan.md`:

| Batch | RAW match | RAW mismatch | Modeled mismatch |
|---|---|---|---|
| batch 1 | 500/500 | 0 | 0 dari 3.500 field |
| batch 2 | 500/500 | 0 | 0 dari 3.500 field |
| batch 3 | 500/500 | 0 | 0 dari 3.500 field |

Verifikasi tambahan dari data Parquet 900K:

| Fakta | Nilai | Implikasi |
|---|---|---|
| Total baris | 900.000 | — |
| Kolom sumber | 55 | `occurrences` hanya memetakan 12 field + geom |
| `gbif_id` unik | 900.000 (0 duplikat) | PK `occurrence_raw(gbif_id)` aman untuk dataset ini |
| `eventDate` null | 0 | fallback 1970-01-01 tidak terpakai di dataset ini |
| `stateProvince` null | **80.577** | di `occurrences` menjadi `'UNKNOWN'` → null asli hilang |
| `individualCount` null | **338.298** | field ini bahkan tidak disimpan di `occurrences` |
| `taxonKey` dengan >1 `scientificName` | **0** | titik loss `taxa` "first row" tidak terjadi di dataset ini |

### 1.4 Gap yang masih nyata

| Gap | Dampak | Perbaikan |
|---|---|---|
| `occurrences.extra_attributes` selalu `{}` (loader tidak mengisinya) | field di luar 12 kolom tidak tersedia di silver | isi dengan field yang tidak dipetakan, atau hapus kolom agar tidak menyesatkan |
| null → `'UNKNOWN'` / `1970-01-01` | modeled tidak bisa membedakan "memang UNKNOWN" vs "sumber null" | tambah flag `*_is_imputed` atau biarkan nullable |
| `occurrences` hanya 12 dari 55 field | wajar untuk silver, tetapi harus eksplisit di laporan | dokumentasikan pemetaan field; field lain lewat raw/Mongo |
| `taxa` mengambil nama ilmiah baris pertama per `taxon_key` | variasi nama hilang dari silver | aman untuk dataset ini (0 konflik), tetap dicatat sebagai risiko desain |
| `payload` JSONB + hash canonical | bukan byte-identik dengan file CSV/Parquet | jika butuh byte-exact, simpan file asli + manifest SHA-256 |
| `ON CONFLICT DO NOTHING` di raw | perubahan data tidak membuat versi baru | tambah history/versioning jika update/delete masuk scope |
| Belum ada audit run rekonstruksi | bukti hanya dari output terminal | tabel `reconstruction_audit` |
| Belum ada view rekonstruksi | orang harus tahu join manual | view `v_occurrence_source` |
| Loader memfilter `taxonKey`/`datasetKey` null **sebelum** menulis raw | jika data sumber punya baris null, baris itu hilang total | pindahkan raw load sebelum filter (di dataset ini 0 baris, jadi belum berdampak) |

### 1.5 DDL yang diusulkan (minimal, tidak merusak)

```sql
-- 1. Flag imputasi: membedakan nilai asli vs nilai pengganti
ALTER TABLE occurrences
    ADD COLUMN IF NOT EXISTS event_date_is_imputed     BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS state_province_is_imputed BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS basis_is_imputed          BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS status_is_imputed         BOOLEAN NOT NULL DEFAULT FALSE;

-- 2. Lineage eksplisit dari silver ke bronze
ALTER TABLE occurrences
    ADD COLUMN IF NOT EXISTS raw_payload_hash TEXT;

CREATE INDEX IF NOT EXISTS idx_occ_raw_hash ON occurrences (raw_payload_hash);

-- 3. Audit setiap uji rekonstruksi
CREATE TABLE IF NOT EXISTS reconstruction_audit (
    audit_id          BIGSERIAL PRIMARY KEY,
    run_id            TEXT NOT NULL,
    source_file       TEXT NOT NULL,
    sample_size       INTEGER NOT NULL,
    total_rows        BIGINT,
    raw_match         INTEGER NOT NULL,
    raw_mismatch      INTEGER NOT NULL,
    modeled_mismatch  INTEGER NOT NULL,
    checked_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. View rekonstruksi
CREATE OR REPLACE VIEW v_occurrence_source AS
SELECT gbif_id, payload, source_file, source_row, payload_hash, ingested_at
FROM occurrence_raw;
```

Opsional, kalau update/delete memang masuk scope:

```sql
CREATE TABLE IF NOT EXISTS occurrence_raw_history (
    history_id  BIGSERIAL PRIMARY KEY,
    gbif_id     BIGINT NOT NULL,
    payload     JSONB NOT NULL,
    payload_hash TEXT NOT NULL,
    operation   TEXT NOT NULL CHECK (operation IN ('INSERT','UPDATE','DELETE')),
    valid_from  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    valid_to    TIMESTAMPTZ
);
```

Yang **tidak perlu**: menambah `gbif_id` lagi ke `occurrences`/PostGIS (sudah ada), atau menambah `gbif_id` ke `taxa`/`datasets` (itu dimensi, bukan fact).

### 1.6 Kalimat siap pakai untuk laporan

> "Skema ternormalisasi di PostgreSQL/PostGIS bukan salinan data awal; ia adalah model query. Jaminan kembali ke data awal diberikan oleh `occurrence_raw` yang menyimpan payload utuh beserta `source_file`, `source_row`, dan `payload_hash`, lalu diverifikasi per field. `gbif_id` sudah menjadi kunci utama `occurrences` dan kunci join ke raw layer. Ke depan, lineage diperkuat dengan `raw_payload_hash`, flag imputasi, dan audit rekonstruksi."

---

## 2. Uji HAProxy — p50/p95/p99 + downtime 10/20/30 detik

### 2.1 Kondisi saat ini (temuan)

| Temuan | Bukti | Akibat |
|---|---|---|
| Ada dua konfigurasi HAProxy yang berbeda | `docker/haproxy/haproxy.cfg` vs `infra/haproxy/haproxy.cfg` | yang dipakai `docker/` (compose line 117), `infra/` tidak terpakai |
| Listener read-any belum ada | `docker/haproxy/haproxy.cfg` hanya 5000 (RW), 5001 (RO), 8404 (stats) | tidak ada jalur baca dua backend untuk menguji failover |
| RO hanya ke replica, tanpa backup primary | `docker/haproxy/haproxy.cfg:11-13` | kalau replica mati, jalur baca ikut mati |
| Script HA tidak lewat HAProxy | `benchmark/run_ha_postgres.py:28-38` memakai port 15432/15433 langsung | yang diuji bukan routing HAProxy |
| Sampel sedikit | 5 request sebelum downtime + loop 0,5 detik saat downtime | 10 detik ≈ 20 sampel, 30 detik ≈ 60 sampel; p99 tidak stabil |
| Percentile digabung semua fase | `run_ha_postgres.py:131-133` memakai `latencies` global | p95/p99 menutupi error saat downtime |
| p99 tidak ada di CSV lama | `postgres_metrics.csv` E8 hanya `latency_avg_ms`, `latency_p95_ms` | belum memenuhi permintaan reviewer |
| Write probe bukan ke tabel inti | `run_ha_postgres.py:54-67` insert ke `sync_outbox`, `gbif_id=999999999`, payload `{"test": true}` | tidak menguji FK, partisi, dan jalur tulis nyata |
| Tidak ada verifikasi setelah recovery | script hanya `start pg-primary` | tidak terbukti data insert sampai ke replica |

Angka E8 legacy yang ada sekarang:

| Run | Failover | Error | Correctness | Avg | p95 |
|---|---|---|---|---|---|
| E8.1 300K | 3,797 s | 0% | 25 | 1.449 ms | 2.200 ms |
| E8.2 600K | 4,899 s | 0% | 25 | 1.477 ms | 2.196 ms |
| E8.3 900K | 3,753 s | 0% | 25 | 1.464 ms | 2.208 ms |

Angka ini **belum layak** untuk klaim p50/p95/p99 karena `correctness=25` (hanya 25 request) dan tidak ada p99.

### 2.2 Konfigurasi HAProxy yang diusulkan

```haproxy
global
    log stdout format raw local0
    maxconn 1000

defaults
    log     global
    mode    tcp
    option  tcplog
    option  dontlognull
    retries 3
    timeout connect 2s
    timeout client  30s
    timeout server  30s

listen stats
    mode http
    bind *:8404
    stats enable
    stats uri /stats
    stats refresh 5s

# 5000 -> write / read-write, hanya primary
listen postgres_rw
    bind *:5000
    option pgsql-check user biotrack
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2

# 5001 -> read-only, replica diutamakan, primary sebagai backup
listen postgres_ro
    bind *:5001
    balance roundrobin
    option pgsql-check user biotrack
    server pg-replica pg-replica:5432 check inter 1s fall 2 rise 2
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2 backup

# 5002 -> read-any, kedua node aktif (roundrobin), untuk membuktikan failover baca
listen postgres_read_any
    bind *:5002
    balance roundrobin
    option pgsql-check user biotrack
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2
    server pg-replica pg-replica:5432 check inter 1s fall 2 rise 2
```

Tambahan di `docker-compose.yml`:

```yaml
ports:
  - "127.0.0.1:${BIOTRACK_HAPROXY_RW_PORT:-15000}:5000"
  - "127.0.0.1:${BIOTRACK_HAPROXY_RO_PORT:-15001}:5001"
  - "127.0.0.1:${BIOTRACK_HAPROXY_READANY_PORT:-15002}:5002"   # baru
  - "127.0.0.1:${BIOTRACK_HAPROXY_STATS_PORT:-18404}:8404"
```

Catatan: `.env.example` masih memakai nama lama `HAPROXY_*`, sedangkan compose memakai `BIOTRACK_HAPROXY_*`. Samakan agar tidak membingungkan.

### 2.3 Matriks skenario yang harus dijalankan

| Skenario | Aksi | Listener | Yang diukur | Ekspektasi |
|---|---|---|---|---|
| Baseline | tidak ada node dimatikan | 15001, 15002, 15000 | p50/p95/p99 | normal |
| Primary down 10s | `docker compose stop pg-primary` | 15001 (RO) | baca | tetap jalan (replica) |
| Primary down 10s | idem | 15002 (read-any) | baca + backend | pindah ke replica |
| Primary down 10s | idem | 15000 (RW) | 1 INSERT | **gagal** (tidak ada write failover) |
| Primary down 10s | `start pg-primary` | 15000 | retry INSERT | sukses, terverifikasi di primary + replica |
| Primary down 20s / 30s | ulangi | idem | idem | idem |
| Replica down 10/20/30s | `stop pg-replica` | 15001 | baca | fallback ke primary (karena `backup`) |
| Replica down 10/20/30s | idem | 15002 | baca | tetap jalan via primary |
| Replica down 10/20/30s | idem | 15000 | tulis | tidak terpengaruh |

Satu run = satu skenario + satu durasi. Jangan gabungkan primary-down dan replica-down dalam satu angka.

### 2.4 Metode p50/p95/p99 yang benar

**Definisi**

- **p50 (median)**: 50% request selesai ≤ nilai ini.
- **p95**: 95% request selesai ≤ nilai ini; menunjukkan tail latency.
- **p99**: 99% request selesai ≤ nilai ini; sangat sensitif terhadap outlier dan jumlah sampel.

**Perhitungan**

```python
import numpy as np
p50, p95, p99 = np.percentile(values, [50, 95, 99], method="linear")
```

- Gunakan `method="linear"` (default NumPy) dan **tulis metode ini di laporan**.
- Hitung **per fase**, bukan digabung:
  - `baseline` (sebelum downtime)
  - `during` (saat downtime)
  - `recovery` (setelah node hidup)
- Jangan masukkan warm-up (mis. 50 request pertama) ke sampel.
- Request gagal/timeout **tidak dimasukkan ke latency**, tetapi dihitung terpisah sebagai `error_count` dan `timeout_count`.
- Jika timeout dianggap latency, batasi (mis. 2.000 ms) dan sebut sebagai "capped latency".
- **Jumlah sampel**: minimal 100 untuk p99, ideal ≥1.000 per fase. Untuk downtime 10 detik, jangan pakai `sleep(0.5)`; gunakan loop tanpa sleep atau beberapa worker agar sampel cukup. Jika tetap <100, tulis "p99 indikatif, N=…".
- **Koneksi**: sebutkan apakah tiap request membuka koneksi baru (menguji routing HAProxy) atau memakai connection pool (mengukur query saja). Untuk uji failover, koneksi baru per request lebih relevan, tetapi latency-nya termasuk TCP + auth.
- **Ulangi 3 run** dan laporkan median antar-run + min–max, bukan satu run.
- **Clock**: `time.perf_counter()`.
- **Konsistensi query**: semua fase memakai query dan parameter yang sama.

**Yang harus ada di tabel hasil**

| Kolom | Isi |
|---|---|
| `run_id` | penanda run |
| `skenario` | primary_down / replica_down / baseline |
| `listener` | 15000 / 15001 / 15002 |
| `fase` | baseline / during / recovery |
| `n` | jumlah sampel |
| `success` / `error` / `timeout` | jumlah |
| `p50_ms` / `p95_ms` / `p99_ms` | hasil |
| `backend` | primary / replica (dari `pg_is_in_recovery()`) |
| `write_status` | SUCCESS / FAILED_AS_EXPECTED |
| `verified_on_replica` | true/false |

### 2.5 Query lookup yang harus diperjelas

Query probe baca yang disarankan:

```sql
SELECT o.gbif_id, t.scientific_name, o.event_date,
       o.decimal_latitude, o.decimal_longitude
FROM occurrences o
JOIN taxa t ON t.taxon_key = o.taxon_key
WHERE o.gbif_id = %s
  AND o.event_year = %s;
```

Alasan:

- `occurrences` dipartisi `RANGE (event_year)` dan PK-nya `(gbif_id, event_year)`.
- Tanpa `event_year`, planner harus memeriksa **semua partisi**. Dengan `event_year`, hanya satu partisi yang dibuka (partition pruning).
- Hasil harus **1 baris**; ini point lookup, bukan scan.
- Sampel: 1.000 pasangan `(gbif_id, event_year)` acak dari Parquet, disimpan sebagai fixture agar semua engine/run memakai ID yang sama.
- Verifikasi plan:

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT ... WHERE gbif_id = ... AND event_year = ...;
```

Yang harus terlihat: `Append` → `Index Scan` pada satu partisi, bukan `Seq Scan`.

Catatan: `run_ha_postgres.py` sekarang memakai `SELECT gbif_id FROM occurrences LIMIT 1;` — itu **bukan point lookup** dan tidak memakai parameter. Ganti dengan query di atas.

Untuk lookup raw (tanpa partisi):

```sql
SELECT payload
FROM occurrence_raw
WHERE gbif_id = %s;
```

### 2.6 Data yang diinsert saat downtime

Gunakan **satu baris uji nyata** ke tabel inti, bukan ke `sync_outbox`:

```sql
-- taxon_key & dataset_key diambil dari DB (yang sudah ada), bukan hardcode
INSERT INTO occurrences (
    gbif_id, taxon_key, dataset_key, event_date, event_year,
    event_month, event_day, decimal_latitude, decimal_longitude,
    state_province, basis_of_record, occurrence_status
) VALUES (
    990000000001,          -- ID uji, di luar rentang data asli (max 6,9 miliar)
    :taxon_key,            -- ambil satu dari tabel taxa
    :dataset_key,          -- ambil satu dari tabel datasets
    DATE '2025-12-05',
    2025, 12, 5,           -- masuk partisi occurrences_2025
    -7.7956, 110.3695,     -- Yogyakarta
    'DI Yogyakarta',
    'HUMAN_OBSERVATION',
    'PRESENT'
)
ON CONFLICT (gbif_id, event_year) DO NOTHING;
```

Agar tetap konsisten dengan prinsip rekonstruksi, tulis juga raw-nya dalam transaksi yang sama:

```sql
INSERT INTO occurrence_raw (
    gbif_id, payload, source_file, source_row, payload_hash
) VALUES (
    990000000001,
    :payload::jsonb,
    'ha_probe',
    NULL,
    :sha256
)
ON CONFLICT (gbif_id) DO NOTHING;
```

Yang harus dicatat di laporan:

1. **Tabel & kolom** yang diinsert (di atas).
2. **Nilai** `gbif_id`, `taxon_key`, `dataset_key`, `event_date`, koordinat.
3. **Transaksi**: `BEGIN; INSERT occurrences; INSERT occurrence_raw; COMMIT;`
4. **Ekspektasi saat primary mati**: `FAILED` (connection refused) — ini temuan, bukan bug.
5. **Setelah recovery**: retry dengan `ON CONFLICT DO NOTHING`, lalu verifikasi:

```sql
-- di primary
SELECT gbif_id FROM occurrences WHERE gbif_id = 990000000001 AND event_year = 2025;
SELECT gbif_id FROM occurrence_raw WHERE gbif_id = 990000000001;

-- di replica
SELECT pg_is_in_recovery();  -- true
SELECT gbif_id FROM occurrences WHERE gbif_id = 990000000001 AND event_year = 2025;
```

6. **Cleanup** setelah uji:

```sql
DELETE FROM occurrences   WHERE gbif_id = 990000000001 AND event_year = 2025;
DELETE FROM occurrence_raw WHERE gbif_id = 990000000001;
```

Alternatif yang lebih aman: buat tabel khusus `ha_probe` dan insert ke situ. Namun itu **tidak** menguji FK, partisi, dan jalur tulis `occurrences`, jadi kurang kuat untuk klaim HA tulis.

---

## 3. Tiga hal yang harus diperjelas di laporan

### 3.1 Data apa yang diinsert saat downtime

Tulis eksplisit:

> "Saat `pg-primary` dimatikan, dilakukan satu INSERT ke `occurrences` melalui HAProxy port 15000 dengan `gbif_id = 990000000001`, `taxon_key` dan `dataset_key` yang sudah ada, `event_date = 2025-12-05`, koordinat Yogyakarta, dan `event_year = 2025` (partisi `occurrences_2025`). INSERT yang sama juga menulis `occurrence_raw` dengan `payload_hash` SHA-256. Hasil yang diharapkan saat downtime adalah `FAILED` karena belum ada write failover otomatis. Setelah primary hidup, INSERT diulang dengan `ON CONFLICT DO NOTHING`, lalu diverifikasi di primary dan replica."

Sertakan potongan SQL dan hasil `SUCCESS`/`FAILED` per durasi.

### 3.2 Metode p50/p95/p99

Tulis eksplisit:

> "Latency diukur dengan `time.perf_counter()` dari sebelum `psycopg.connect()` sampai `fetchone()` mengembalikan hasil, sehingga mencakup TCP handshake, autentikasi, dan query. Setiap fase (baseline/during/recovery) dihitung terpisah dengan `numpy.percentile(..., method='linear')`. Request gagal dan timeout tidak dimasukkan ke latency; keduanya dilaporkan terpisah. Warm-up 50 request dibuang. Setiap skenario diulang 3 kali; angka yang dilaporkan adalah median antar-run."

Sebutkan juga:

- jumlah sampel per fase;
- apakah koneksi baru per request;
- timeout yang dipakai (mis. 2.000 ms);
- apakah p99 stabil (N ≥ 100) atau hanya indikatif.

### 3.3 Query lookup

Tulis eksplisit:

> "Probe baca menggunakan point lookup `SELECT o.gbif_id, t.scientific_name, o.event_date, o.decimal_latitude, o.decimal_longitude FROM occurrences o JOIN taxa t ON t.taxon_key = o.taxon_key WHERE o.gbif_id = $1 AND o.event_year = $2`. `event_year` disertakan agar partition pruning aktif. Setiap request mengembalikan tepat 1 baris. Parameter diambil dari 1.000 pasangan `(gbif_id, event_year)` acak yang sama untuk semua engine dan semua run."

Tambahkan `EXPLAIN (ANALYZE, BUFFERS)` sebagai lampiran.

---

## 4. Template tabel hasil untuk laporan

| Run | Skenario | Listener | Fase | N | Sukses | Error | Timeout | p50 (ms) | p95 (ms) | p99 (ms) | Backend | Write | Verified replica |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| pg_ha_10s_... | primary_down | 15001 RO | baseline | 1000 | 1000 | 0 | 0 | | | | replica | — | — |
| pg_ha_10s_... | primary_down | 15001 RO | during | 1000 | 1000 | 0 | 0 | | | | replica | — | — |
| pg_ha_10s_... | primary_down | 15002 any | during | 1000 | 1000 | 0 | 0 | | | | replica | — | — |
| pg_ha_10s_... | primary_down | 15000 RW | during | 1 | 0 | 1 | 0 | — | — | — | — | FAILED | — |
| pg_ha_10s_... | primary_down | 15000 RW | recovery | 1 | 1 | 0 | 0 | — | — | — | primary | SUCCESS | true |

---

## 5. Klaim yang boleh dan tidak boleh

**Boleh:**

- "Ketersediaan baca terjaga saat primary mati; HAProxy mengalihkan trafik ke replica."
- "Tulis ke primary gagal saat primary mati; belum ada write failover otomatis."
- "Setelah primary hidup, tulis berhasil dan tereplikasi ke replica dalam … detik."
- "p50/p95/p99 per fase: … (N=…, 3 run)."

**Tidak boleh:**

- "Sistem highly available penuh" — tulis belum failover.
- "Failover tulis otomatis" — butuh Patroni/repmgr.
- "p99 = … ms" jika N < 100 tanpa catatan indikatif.
- "0% error" tanpa menyebut bahwa yang diuji hanya baca dan ada retry/routing.
- "pg-primary mati = seluruh sistem mati" — replica masih melayani baca.

---

## 6. Prioritas tindakan

| Prioritas | Tindakan | File |
|---|---|---|
| 1 | Satukan konfigurasi HAProxy: tambah `postgres_read_any:5002`, backup primary di RO, `pgsql-check` | `docker/haproxy/haproxy.cfg`, `docker-compose.yml`, `.env.example` |
| 2 | Tulis ulang benchmark HA: lewat HAProxy, per fase, N≥1000, p50/p95/p99, backend tracking, write probe nyata + verifikasi | `benchmark/run_ha_postgres.py` |
| 3 | Tambah flag imputasi + `raw_payload_hash` + `reconstruction_audit` + view | `database/postgres/schema.sql` (atau migration baru) |
| 4 | Jalankan matriks 10/20/30 detik, isi tabel laporan | `docs/` + `benchmark/results/` |
| 5 | (Opsional) tambah history raw untuk update/delete | schema |

---

## 7. Satu paragraf jawaban untuk reviewer

> "Skema ternormalisasi memang tidak menyimpan ulang seluruh data mentah; itu by design. Yang menjamin rekonstruksi adalah `occurrence_raw` yang menyimpan 55 field utuh plus `source_file`, `source_row`, dan `payload_hash`, dan sudah diuji 0 mismatch pada 3×500 sampel. `gbif_id` sudah ada di `occurrences` sebagai primary key dan join key, jadi tidak perlu ditambahkan lagi. Yang kami perkuat ke depan adalah lineage (`raw_payload_hash`), flag imputasi untuk nilai null yang diganti `'UNKNOWN'`, audit rekonstruksi, dan view sumber. Untuk HA, kami setuju uji p50/p95/p99 per fase dengan downtime 10/20/30 detik dan satu INSERT nyata ke `occurrences`; uji akan dijalankan lewat HAProxy (15000/15001/15002), bukan koneksi langsung, dan hasil tulis diverifikasi di primary serta replica setelah recovery."
