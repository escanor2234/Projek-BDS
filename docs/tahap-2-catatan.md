# Tahap 2 — Raw Layer & Uji Rekonstruksi

Tanggal: 4 Desember 2026
Branch: `fix/schema-raw-and-ha`

---

## Tujuan

1. Menyimpan baris GBIF **utuh** agar database bisa kembali ke data awal.
2. Membuktikan rekonstruksi dengan uji terukur, bukan klaim.
3. Memuat ulang 900K ke PostgreSQL (volume lama hilang).

---

## Perubahan file

| File | Perubahan |
|---|---|
| `database/postgres/schema.sql` | Tambah tabel `occurrence_raw` + index `source_file` |
| `etl/load_postgres.py` | Isi `occurrence_raw` via temp table + COPY (streaming, hemat RAM) |
| `etl/verify_reconstruction.py` | **Baru** — uji rekonstruksi raw & modeled |
| `etl/load_postgres.py` | Perbaiki fallback port `POSTGRES_PORT=5432` → `15432` |
| `benchmark/run_postgres.py` | Perbaikan port yang sama |
| `etl/load_mongodb.py` | Perbaiki fallback `MONGO_PORT=27017` → `37017` |
| `app/api.py` | Perbaikan port Mongo yang sama |

### DDL yang ditambahkan

```sql
CREATE TABLE IF NOT EXISTS occurrence_raw (
    gbif_id      BIGINT PRIMARY KEY,
    payload      JSONB NOT NULL,
    source_file  TEXT NOT NULL,
    source_row   INTEGER,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_raw_source_file ON occurrence_raw (source_file);
```

---

## Bug konfigurasi yang ditemukan

`.env` berisi:

```text
POSTGRES_PORT=5432     # port di dalam container
MONGO_PORT=27017       # port di dalam container
```

Loader memakai nilai itu sebagai fallback, padahal dari host port yang benar:

```text
PostgreSQL : 15432 (primary) / 15433 (replica)
MongoDB    : 37017
```

Akibatnya loader gagal `ConnectionTimeout`. Sudah diperbaiki: hanya memakai
`BIOTRACK_*_PORT` dengan default port host.

---

## Hasil pemuatan

| Batch | Baris | Waktu | Throughput |
|---|---|---|---|
| `batch_1_300k.parquet` | 300.000 | 86,99 s | 3.449 rec/s |
| `batch_2_300k.parquet` | 300.000 | 130,97 s | 2.291 rec/s |
| `batch_3_300k.parquet` | 300.000 | 121,09 s | 2.478 rec/s |

### Verifikasi jumlah

| Objek | Jumlah |
|---|---|
| `occurrences` | **900.000** |
| `occurrence_raw` | **900.000** |
| `taxa` | 28.653 |
| `datasets` | 157 |
| `payload_hash` NULL | **0** |
| Replica `occurrences` | **900.000** (streaming) |

### Ukuran

| Objek | Ukuran |
|---|---|
| `occurrence_raw` | 1.787 MB (±2 KB/baris) |
| `occurrences` + partisi | 256 MB |
| Total database | 2.072 MB |

---

## Hasil uji rekonstruksi

Perintah:

```powershell
.venv\Scripts\python.exe etl\verify_reconstruction.py data\processed\batch_1_300k.parquet --sample 500
```

| Batch | RAW match | RAW mismatch | Modeled mismatch |
|---|---|---|---|
| batch 1 | 500/500 | 0 | 0 dari 3.500 field |
| batch 2 | 500/500 | 0 | 0 dari 3.500 field |
| batch 3 | 500/500 | 0 | 0 dari 3.500 field |

**Artinya:** `occurrence_raw.payload` identik dengan baris Parquet, dan join
`occurrences + taxa + datasets` menghasilkan nilai yang sama dengan sumber
setelah aturan normalisasi.

---

## Catatan penting (jujur untuk presentasi)

1. **19.279 baris tidak punya `eventDate`.**
   Loader mengisinya `1970-01-01` (fallback), sedangkan di raw tetap `null`.
   Uji rekonstruksi menghitung ini sebagai fallback yang terdokumentasi, bukan
   kehilangan data.

2. **`taxa.scientific_name` diambil dari baris pertama per `taxon_key`.**
   Jika satu taks on punya variasi nama ilmiah antar-occurrence, variasi itu
   hanya tersimpan di `occurrence_raw`, tidak di `taxa`. Pada sampel 500 tidak
   ditemukan mismatch, tetapi secara desain ini tetap titik loss yang perlu
   disebut.

3. **Biaya loader naik** karena menulis raw layer (±2 KB/baris).
   Jika E1 dibandingkan dengan hasil lama, angka ingest PostgreSQL tidak lagi
   apple-to-apple. Untuk benchmark E1, muat `occurrence_raw` **terpisah** atau
   catat bahwa E1 baru mencakup raw layer.

4. **Disk +1,8 GB.** Perlu diperhitungkan di E7 jika raw layer ikut dihitung.

---

## Definisi selesai — status

- [x] `SELECT count(*) FROM occurrence_raw` = 900.000
- [x] `payload_hash` tidak ada yang NULL
- [x] mismatch rekonstruksi = 0 (raw & modeled, 3 batch × 500 sampel)
- [x] Replica menerima 900.000 baris (`streaming`)
- [x] `occurrence_raw` ada di schema.sql dan database

---

## Berikutnya (Tahap 3)

1. Arsipkan/migrasi `postgres_metrics.csv` agar skema kolom konsisten.
2. Tambah `run_id` di output benchmark.
3. Pastikan `run_postgres.py` tidak mencampur header lama.
