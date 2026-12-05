# Tahap 0 & 1 — Catatan Eksekusi

Tanggal: 4 Desember 2026
Branch kerja: `fix/schema-raw-and-ha`

---

## Tahap 0 — Pengamanan & cek kondisi

### Yang sudah dilakukan

| Langkah | Status | Catatan |
|---|---|---|
| Buat branch kerja | ✅ | `fix/schema-raw-and-ha` (dari `dev`) |
| Backup CSV hasil | ✅ | `benchmark/results/archive/` berisi 8 CSV |
| Nyalakan Docker Desktop | ✅ | Server 29.2.1 |
| Cek container | ⚠️ | Hanya ClickHouse yang hidup |
| Nyalakan ulang stack | ✅ | Semua 13 service naik (2 init `Exited (0)`) |
| Perbaiki line ending `init.sh` | ✅ | CRLF → LF (penyebab `set: Illegal option -`) |
| Tambah `.gitattributes` | ✅ | `*.sh text eol=lf` agar tidak terulang |
| Verifikasi replikasi | ✅ | `postgres-replica / streaming / async` |
| HAProxy stats | ✅ | `http://127.0.0.1:18404/stats` → 200 |

### Status data setelah stack hidup

| Database | Jumlah baris | Keterangan |
|---|---|---|
| ClickHouse | **900.000** | volume selamat |
| MongoDB | **0** | volume hilang, harus reload |
| PostgreSQL | **tabel `occurrences` belum ada** | database kosong, harus load + schema |

### Temuan penting

1. **Volume PostgreSQL & MongoDB hilang.** Yang tersisa hanya:
   - `biotrack-replicated_clickhouse_data`
   - `biotrack-replicated_clickhouse_data_2`
   - `biotrack-replicated_clickhouse_keeper_data`

   Artinya data 900K di PostgreSQL dan MongoDB **sudah tidak ada** dan harus dimuat ulang dari `data/processed/*.parquet`. ClickHouse masih menyimpan data.

2. **CSV lama tetap aman** di `benchmark/results/archive/` (8 file, termasuk `postgres_metrics.csv` versi 19 kolom).

3. **Jangan** menjalankan `docker compose down -v` mulai sekarang.

### Konsekuensi untuk Tahap 2

Karena PostgreSQL kosong, tidak perlu "backfill" raw table. Cukup:

1. Terapkan schema baru (termasuk `occurrence_raw`).
2. Load 300K / 600K / 900K dari Parquet.
3. Raw table terisi pada saat load yang sama.

Ini justru lebih bersih daripada memigrasikan data lama.

---

## Tahap 1 — Keputusan desain

### Keputusan 1 — Rekonstruksi data: **Raw table JSONB**

**Dipilih:** opsi A — tabel `occurrence_raw`.

**Alasan:**
- Menjawab langsung masukan "skema bagus harus bisa kembali ke data awal".
- Tidak membebani tabel `occurrences` yang dipakai query analitik.
- Bisa diuji objektif lewat perbandingan hash/field terhadap Parquet.

**Implikasi:**

```sql
CREATE TABLE occurrence_raw (
    gbif_id      BIGINT PRIMARY KEY,
    payload      JSONB NOT NULL,
    source_file  TEXT NOT NULL,
    source_row   INT,
    ingested_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_hash TEXT NOT NULL
);
```

- Loader `etl/load_postgres.py` harus mengisi tabel ini.
- Uji rekonstruksi: 500–1.000 `gbif_id` acak, bandingkan dengan baris Parquet, laporkan `mismatch`.
- Perkiraan tambahan disk: payload JSON ±1–2 KB/baris → ±1–2 GB untuk 900K. Perlu dicek setelah load.

**Definisi selesai:**
- [ ] `SELECT count(*) FROM occurrence_raw` = 900.000
- [ ] `payload_hash` tidak ada yang NULL
- [ ] mismatch rekonstruksi = 0 (atau setiap mismatch dijelaskan)

---

### Keputusan 2 — Klaim HA: **Read availability + listener read-any**

**Dipilih:** opsi A+B.

**Kondisi HAProxy saat ini:**

| Listener | Port | Backend | Perilaku saat primary mati |
|---|---|---|---|
| `postgres_rw` | 15000 | hanya `pg-primary` | **tulis gagal** (tidak ada failover) |
| `postgres_ro` | 15001 | hanya `pg-replica` | baca tetap jalan, tanpa failover |
| `stats` | 18404 | — | — |

**Rencana perubahan `docker/haproxy/haproxy.cfg`:**

```haproxy
listen postgres_rw
    bind :5000
    server primary pg-primary:5432 check

listen postgres_ro
    bind :5001
    server standby pg-replica:5432 check

# BARU: jalur baca dengan dua backend → menunjukkan routing failover
listen postgres_read_any
    bind :5002
    balance roundrobin
    server primary pg-primary:5432 check
    server standby pg-replica:5432 check backup
```

Tambahan port host:

```yaml
- "127.0.0.1:${BIOTRACK_HAPROXY_READANY_PORT:-15002}:5002"
```

**Yang akan diukur:**

| Metrik | Jalur | Ekspektasi |
|---|---|---|
| p50/p95/p99 baca | `15001` (RO) | stabil, 0% error saat primary mati |
| failover baca | `15002` (read-any) | trafik pindah ke standby, error hanya in-flight |
| tulis saat downtime | `15000` (RW) | **gagal 100%** — ini temuan, bukan bug |
| tulis setelah recovery | `15000` | sukses, data sampai ke replica |
| recovery | semua | < 10 detik setelah primary hidup |

**Klaim yang boleh dibuat:**
- ✅ "Ketersediaan baca terjaga saat primary mati."
- ✅ "Routing baca berpindah otomatis ke standby."
- ❌ "Sistem highly available penuh" (tulis belum failover).
- ❌ "Failover tulis otomatis" (butuh Patroni/repmgr, di luar scope).

**Definisi selesai:**
- [ ] Listener `15002` bisa diakses
- [ ] Saat primary dimatikan, `15002` tetap melayani baca
- [ ] Saat primary dimatikan, `15000` menolak tulis dan tercatat `FAILED`
- [ ] Setelah primary hidup, tulis sukses dan tereplikasi

---

## Yang belum dikerjakan (Tahap 2+)

| Tahap | Isi | Status |
|---|---|---|
| 2 | ALTER schema, raw table, loader, uji rekonstruksi | ⬜ |
| 3 | Arsipkan/migrasi CSV + `run_id` | ⬜ |
| 4 | Perbaiki script HA (HAProxy, sampel, fase, write probe) | ⬜ |
| 5 | API + dashboard | ⬜ |
| 6 | Jalankan 12 run | ⬜ |
| 7 | Dokumentasi & commit | ⬜ |
