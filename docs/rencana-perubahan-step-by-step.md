# Rencana Perubahan Step-by-Step (Reviewer: Skema & HA)

Dokumen ini dibuat agar tiap perubahan bisa dikerjakan dan dicek satu per satu.
**Jangan gabung beberapa step dalam satu commit** supaya mudah rollback.

> **Status 5 Des 2026:** A1, A2, A3 sudah dikerjakan dan diperkuat dengan
> **3 repeat × 500 sampel/fase**. Hasil final ada di `docs/tahap-4-catatan.md`.
> Berikutnya B1 (migration schema).

Legenda:

- **[WAJIB]** = menjawab masukan reviewer.
- **[OPSIONAL]** = penguatan, boleh ditunda.
- **Stop point** = berhenti di sini, cek hasil, baru lanjut.

---

## Fase A — HAProxy & Uji HA

### Step A1 [WAJIB] — Satukan konfigurasi HAProxy

**Tujuan:** hanya ada satu konfigurasi yang dipakai, dan ada jalur `read-any` untuk membuktikan failover baca.

**File:**

- `docker/haproxy/haproxy.cfg` (yang benar-benar dipakai compose)
- `infra/haproxy/haproxy.cfg` (tidak dipakai — hapus atau beri catatan "arsip")
- `docker-compose.yml`
- `.env.example`

**Perubahan `docker/haproxy/haproxy.cfg`:**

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

# 5000: write / read-write -> hanya primary
listen postgres_rw
    bind *:5000
    option pgsql-check user biotrack
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2

# 5001: read-only -> replica diutamakan, primary backup
listen postgres_ro
    bind *:5001
    balance roundrobin
    option pgsql-check user biotrack
    server pg-replica pg-replica:5432 check inter 1s fall 2 rise 2
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2 backup

# 5002: read-any -> kedua node aktif, untuk uji failover
listen postgres_read_any
    bind *:5002
    balance roundrobin
    option pgsql-check user biotrack
    server pg-primary pg-primary:5432 check inter 1s fall 2 rise 2
    server pg-replica pg-replica:5432 check inter 1s fall 2 rise 2
```

**Perubahan `docker-compose.yml`** (di service `haproxy`, bagian `ports`):

```yaml
      - "127.0.0.1:${BIOTRACK_HAPROXY_RW_PORT:-15000}:5000"
      - "127.0.0.1:${BIOTRACK_HAPROXY_RO_PORT:-15001}:5001"
      - "127.0.0.1:${BIOTRACK_HAPROXY_READANY_PORT:-15002}:5002"   # baru
      - "127.0.0.1:${BIOTRACK_HAPROXY_STATS_PORT:-18404}:8404"
```

**Perubahan `.env.example`:** tambahkan `BIOTRACK_HAPROXY_READANY_PORT=15002`, dan samakan nama variabel dengan yang dipakai compose (`BIOTRACK_*`, bukan `HAPROXY_*`).

**Cara menerapkan:**

```powershell
docker compose up -d haproxy
docker compose ps haproxy
```

**Verifikasi:**

```powershell
# stats
Invoke-WebRequest http://127.0.0.1:18404/stats -UseBasicParsing | Select-Object StatusCode

# read-any harus bisa diakses
psql "postgresql://biotrack:biotrack_pass@127.0.0.1:15002/biotrack" -c "SELECT pg_is_in_recovery();"
```

**Rollback:** `git checkout -- docker/haproxy/haproxy.cfg docker-compose.yml`, lalu `docker compose up -d haproxy`.

**Stop point:** pastikan 15002 hidup dan 15001 tetap hidup. Jangan lanjut sebelum ini beres.

---

### Step A2 [WAJIB] — Tulis ulang benchmark HA

**File:** `benchmark/run_ha_postgres.py`

**Yang diubah:**

1. **DSN lewat HAProxy**, bukan port database langsung:

```python
# 15000 = write, 15001 = read-only, 15002 = read-any
host = os.getenv("POSTGRES_HOST", "127.0.0.1")
rw  = f"postgresql://{user}:{pw}@{host}:{rw_port}/{db}"
ro  = f"postgresql://{user}:{pw}@{host}:{ro_port}/{db}"
any = f"postgresql://{user}:{pw}@{host}:{any_port}/{db}"
```

2. **Probe baca = point lookup** (bukan `LIMIT 1`):

```sql
SELECT o.gbif_id, t.scientific_name, o.event_date,
       o.decimal_latitude, o.decimal_longitude
FROM occurrences o
JOIN taxa t ON t.taxon_key = o.taxon_key
WHERE o.gbif_id = %s
  AND o.event_year = %s;
```

Sampel: 1.000 pasangan `(gbif_id, event_year)` acak dari Parquet, disimpan sebagai fixture.

3. **Setiap request mencatat backend:**

```sql
SELECT pg_is_in_recovery();  -- true = replica, false = primary
```

4. **Tiga fase terpisah:** `baseline`, `during`, `recovery`. Jangan digabung.

5. **Jumlah sampel:** argumen `--samples` (default 1000), warm-up 50 request.

6. **Write probe nyata:** ke `occurrences` + `occurrence_raw`, bukan `sync_outbox`:

```sql
INSERT INTO occurrences (
    gbif_id, taxon_key, dataset_key, event_date, event_year,
    event_month, event_day, decimal_latitude, decimal_longitude,
    state_province, basis_of_record, occurrence_status
) VALUES (
    990000000001, %s, %s, DATE '2025-12-05', 2025, 12, 5,
    -7.7956, 110.3695, 'DI Yogyakarta', 'HUMAN_OBSERVATION', 'PRESENT'
) ON CONFLICT (gbif_id, event_year) DO NOTHING;
```

7. **Setelah recovery:** retry write, lalu verifikasi di primary dan replica.

8. **CSV baru:** `benchmark/results/postgres_ha_downtime_metrics.csv` dengan kolom:

```text
run_id, scenario, listener, phase, n, success, error, timeout,
p50_ms, p95_ms, p99_ms, backend_primary, backend_replica,
write_status, verified_primary, verified_replica, downtime_s
```

9. **`docker compose stop/start` memakai `cwd` repo** agar tidak tergantung direktori aktif.

**Verifikasi:**

```powershell
# dry-run tanpa mematikan node
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario none --downtime 0 --samples 100

# cek CSV
Get-Content benchmark\results\postgres_ha_downtime_metrics.csv -TotalCount 3
```

**Rollback:** `git checkout -- benchmark/run_ha_postgres.py`.

**Stop point:** dry-run menghasilkan p50/p95/p99 dan `backend` terisi. Jangan jalankan skenario stop sebelum dry-run bersih.

---

### Step A3 [WAJIB] — Jalankan matriks HA

**Prasyarat:** Step A1 & A2 selesai; PostgreSQL 900K dan replica `streaming`; tidak ada beban lain.

**Matriks:**

| Skenario | Durasi | Listener baca | Listener tulis |
|---|---|---|---|
| primary_down | 10s, 20s, 30s | 15001 & 15002 | 15000 |
| replica_down | 10s, 20s, 30s | 15001 & 15002 | 15000 |
| baseline | — | 15001 & 15002 | 15000 |

Setiap kombinasi diulang **3 kali**.

**Perintah contoh:**

```powershell
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario primary_down --downtime 10 --samples 1000
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario primary_down --downtime 20 --samples 1000
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario primary_down --downtime 30 --samples 1000
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario replica_down --downtime 10 --samples 1000
# ... ulangi 20s, 30s
```

**Verifikasi:**

- `write_status` saat primary down = `FAILED_AS_EXPECTED`.
- `verified_primary` dan `verified_replica` setelah recovery = `true`.
- `backend` saat primary down = `replica` untuk 15002.
- p99 hanya diklaim jika `n >= 100`.

**Stop point:** simpan CSV mentah; jangan edit manual.

---

## Fase B — Skema Rekonstruksi

### Step B1 [WAJIB] — Tambah migration (jangan ubah schema dasar dulu)

**File baru:** `database/postgres/migrations/001_reconstruction_lineage.sql`

**Isi:**

```sql
ALTER TABLE occurrences
    ADD COLUMN IF NOT EXISTS event_date_is_imputed     BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS state_province_is_imputed BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS basis_is_imputed          BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS status_is_imputed         BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS raw_payload_hash          TEXT;

CREATE INDEX IF NOT EXISTS idx_occ_raw_hash ON occurrences (raw_payload_hash);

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

CREATE OR REPLACE VIEW v_occurrence_source AS
SELECT gbif_id, payload, source_file, source_row, payload_hash, ingested_at
FROM occurrence_raw;
```

**Terapkan ke primary:**

```powershell
psql "postgresql://biotrack:biotrack_pass@127.0.0.1:15432/biotrack" `
  -v ON_ERROR_STOP=1 -f database/postgres/migrations/001_reconstruction_lineage.sql
```

**Verifikasi:**

```sql
-- primary
\d+ occurrences
SELECT count(*) FROM reconstruction_audit;
SELECT * FROM v_occurrence_source LIMIT 1;

-- replica (DDL ikut streaming)
SELECT count(*) FROM reconstruction_audit;
```

**Rollback:**

```sql
DROP VIEW IF EXISTS v_occurrence_source;
DROP TABLE IF EXISTS reconstruction_audit;
ALTER TABLE occurrences
    DROP COLUMN IF EXISTS event_date_is_imputed,
    DROP COLUMN IF EXISTS state_province_is_imputed,
    DROP COLUMN IF EXISTS basis_is_imputed,
    DROP COLUMN IF EXISTS status_is_imputed,
    DROP COLUMN IF EXISTS raw_payload_hash;
```

**Stop point:** kolom dan view ada di primary + replica. Jangan reload data dulu.

---

### Step B2 [OPSIONAL] — Isi flag & hash untuk data lama

Kalau tidak ingin reload 900K, backfill dari raw:

```sql
UPDATE occurrences o
SET event_date_is_imputed     = (r.payload->>'eventDate' IS NULL),
    state_province_is_imputed = (r.payload->>'stateProvince' IS NULL),
    raw_payload_hash          = r.payload_hash
FROM occurrence_raw r
WHERE r.gbif_id = o.gbif_id;
```

**Catatan:** ini UPDATE 900K baris; jalankan saat sepi, dan cek replika tidak tertinggal.

**Verifikasi:**

```sql
SELECT count(*) FILTER (WHERE state_province_is_imputed) FROM occurrences;  -- harus 80.577
SELECT count(*) FILTER (WHERE raw_payload_hash IS NULL) FROM occurrences;  -- harus 0
```

**Stop point:** angka cocok dengan data Parquet.

---

### Step B3 [OPSIONAL] — Update loader untuk load berikutnya

**File:** `etl/load_postgres.py`

**Perubahan:**

1. Saat membangun `row_vals` untuk COPY `occurrences`, tambahkan 4 flag:

```python
event_date_missing = r.get("eventDate") is None
state_missing      = r.get("stateProvince") is None
basis_missing      = r.get("basisOfRecord") is None
status_missing     = r.get("occurrenceStatus") is None
```

2. Tambahkan kolom flag di `copy_sql` dan nilai di `row_vals`.
3. `raw_payload_hash` boleh diisi lewat UPDATE join setelah raw selesai (lebih sederhana daripada mengubah urutan COPY):

```sql
UPDATE occurrences o
SET raw_payload_hash = r.payload_hash
FROM occurrence_raw r
WHERE r.gbif_id = o.gbif_id
  AND o.raw_payload_hash IS NULL;
```

4. **Jangan** memfilter `taxonKey`/`datasetKey` sebelum menulis raw. Idealnya raw ditulis dari `df` asli; baris yang tidak bisa masuk `occurrences` tetap tersimpan di raw. Untuk dataset ini 0 baris, jadi bisa ditunda.

**Verifikasi:** load 1 batch kecil (mis. 10K) ke database uji, lalu cek flag dan hash.

**Stop point:** E1 benchmark lama akan berubah karena ada kolom tambahan; catat di laporan.

---

### Step B4 [WAJIB] — Perkuat uji rekonstruksi

**File:** `etl/verify_reconstruction.py`

**Perubahan:**

1. Tambah opsi `--full` untuk memeriksa semua baris, bukan sampel.
2. Bandingkan checksum:

```sql
SELECT count(*), sum(hashtext(payload::text)) FROM occurrence_raw;
```

Bandingkan dengan `count` + hash yang dihitung dari Parquet.
3. Tulis hasil ke `reconstruction_audit`:

```sql
INSERT INTO reconstruction_audit
(run_id, source_file, sample_size, total_rows, raw_match, raw_mismatch, modeled_mismatch)
VALUES (...);
```

4. Tetap laporkan mismatch per field (7 field modeled) dan mismatch raw penuh.

**Verifikasi:**

```powershell
.venv\Scripts\python.exe etl\verify_reconstruction.py data\processed\batch_1_300k.parquet --sample 1000
.venv\Scripts\python.exe etl\verify_reconstruction.py data\processed\batch_1_300k.parquet --full
```

**Stop point:** `raw_mismatch=0`, `modeled_mismatch=0`, dan ada baris baru di `reconstruction_audit`.

---

## Fase C — Laporan

### Step C1 [WAJIB] — Perjelas 3 hal yang diminta reviewer

**File:** `docs/insight-analisis-sementara.md` atau dokumen laporan baru.

**Tambahkan sub-bab:**

1. **Data yang diinsert saat downtime**
   - Tabel, kolom, nilai, transaksi, ekspektasi `FAILED`, verifikasi, cleanup.
2. **Metode p50/p95/p99**
   - Definisi, `numpy.percentile(..., method="linear")`, N per fase, fase terpisah, timeout/error, koneksi baru vs pool, 3 run.
3. **Query lookup**
   - SQL lengkap, `event_year` untuk partition pruning, 1 baris, `EXPLAIN (ANALYZE, BUFFERS)`.

**Stop point:** ketiga pertanyaan reviewer terjawab eksplisit, bukan implisit.

---

### Step C2 [WAJIB] — Ganti/mark angka E8 lama

Angka E8 legacy (`correctness=25`, tanpa p99) **jangan dipakai** sebagai klaim baru. Ganti dengan hasil Step A3, atau tandai "preliminary, N=25, tidak dipakai untuk klaim p99".

**Stop point:** tabel E8 di laporan hanya berisi angka dari CSV baru.

---

## Ringkasan checklist

| Step | File utama | Perubahan | Verifikasi | Wajib? |
|---|---|---|---|---|
| A1 | `docker/haproxy/haproxy.cfg`, `docker-compose.yml` | listener 15002, backup, pgsql-check | stats + psql 15002 | Ya |
| A2 | `benchmark/run_ha_postgres.py` | lewat HAProxy, per fase, p99, write probe | dry-run | Ya |
| A3 | `benchmark/results/*.csv` | jalankan 10/20/30 detik | CSV terisi | Ya |
| B1 | `database/postgres/migrations/001_*.sql` | flag, hash, audit, view | `\d+ occurrences` | Ya |
| B2 | SQL manual | backfill flag/hash | angka cocok | Tidak |
| B3 | `etl/load_postgres.py` | isi flag saat load | load kecil | Tidak |
| B4 | `etl/verify_reconstruction.py` | `--full`, audit | mismatch 0 | Ya |
| C1 | `docs/*.md` | 3 klarifikasi | review teks | Ya |
| C2 | `docs/*.md` | ganti angka E8 lama | tabel baru | Ya |

---

## Urutan yang disarankan

1. **A1** → cek HAProxy hidup.
2. **A2** → dry-run benchmark.
3. **A3** → jalankan 10/20/30 detik.
4. **B1** → migration schema.
5. **B4** → verifikasi rekonstruksi + audit.
6. **C1 & C2** → tulis laporan.
7. **B2/B3** → hanya kalau ingin data lama ikut ber-flag dan loader baru.

Dengan urutan ini, masukan reviewer soal HA selesai lebih dulu (paling terlihat), lalu skema diperkuat tanpa harus reload 900K.
