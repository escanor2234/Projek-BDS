# Tahap 3 — Konsistensi CSV & Run ID

Tanggal: 5 Desember 2026
Branch: `fix/schema-raw-and-ha`

---

## Masalah yang diselesaikan

1. `postgres_metrics.csv` masih memakai header lama (19 kolom), sedangkan writer
   baru menulis 13 kolom dengan urutan berbeda. Jika di-append, nilai bergeser:
   - `latency_p50_ms` terbaca sebagai `latency_p95_ms`
   - `latency_p95_ms` terbaca sebagai `correctness`
2. Hasil dari run berbeda tidak bisa dibedakan karena tidak ada penanda run.
3. Setiap script menulis header dengan caranya sendiri (`list(row.keys())`,
   `not OUT_CSV.exists()`), sehingga rawan tidak konsisten.

---

## Perubahan file

| File | Perubahan |
|---|---|
| `benchmark/csv_io.py` | **Baru** — `append_rows()` + `new_run_id()` |
| `benchmark/migrate_results_csv.py` | **Baru** — migrasi header lama |
| `benchmark/run_postgres.py` | Pakai `append_rows`, tambah `run_id` |
| `benchmark/run_clickhouse.py` | Tambah `run_id` + kolom p50/p99 |
| `benchmark/run_ha_postgres.py` | Pakai `append_rows`, tambah `run_id` |
| `benchmark/run_ha_all.py` | Pakai `append_rows`, tambah `run_id` |

### Cara kerja `append_rows`

1. Baca header file yang ada.
2. Jika ada kolom baru → **lebarkan header** dan tulis ulang file; baris lama
   diisi kosong hanya pada kolom baru (nilai lama tidak bergeser).
3. Append baris baru dengan urutan sesuai header.
4. Jika file belum ada → tulis header baru.

`run_id` berformat `{prefix}_{YYYYMMDD_HHMMSS}`, contoh:
`pg_20261205_101500`, `ch_20261205_101500`, `pg_ha_10s_20261205_101500`.

---

## Hasil migrasi

| File | Baris | Kolom | run_id |
|---|---|---|---|
| `postgres_metrics.csv` | 22 | 20 | ✅ (lama = `legacy`) |
| `clickhouse_metrics.csv` | 29 | 15 | ✅ |
| `mongodb_e1_bulk_load.csv` | 3 | 12 | ✅ |
| `mongodb_e2_point_lookup.csv` | 3 | 11 | ✅ |
| `mongodb_e3_filter_taxonomy_year.csv` | 9 | 11 | ✅ |
| `mongodb_e4_aggregation.csv` | 9 | 10 | ✅ |
| `mongodb_e5_spatial.csv` | 9 | 9 | ✅ |
| `mongodb_e7_resource_usage.csv` | 9 | 14 | ✅ |

Semua file: **lebar header = lebar setiap baris** (tidak ada pergeseran).

---

## Bukti perilaku append

Uji pada file sementara:

```text
Sebelum:
kode,latency_p95_ms,run_id
E2.1,3.1,legacy

Setelah append baris dengan kolom p50 & p99:
kode,latency_p95_ms,run_id,latency_p50_ms,latency_p99_ms
E2.1,3.1,legacy,,
E2.2,4.2,new,2.0,9.9
```

Baris lama tetap di posisinya; kolom baru ditambahkan di kanan.

---

## Catatan

1. **Script MongoDB tidak ada di repo.** CSV MongoDB dihasilkan di laptop
   Orang 2, sehingga hanya dimigrasikan (ditambah `run_id`) tanpa writer.
2. **`run_clickhouse.py` menimpa file** (`mode="w"`) karena satu run
   menghasilkan seluruh matriks E1–E7. Ini disengaja; `run_id` membedakan run
   pada arsip, bukan di file yang sama.
3. **`p50/p99` ClickHouse masih kosong** karena writer baru menambahkan kolom
   tanpa menghitung nilainya. Perhitungan p50/p99 ClickHouse masuk Tahap 4/6.
4. File lama tetap aman di `benchmark/results/archive/`.

---

## Definisi selesai — status

- [x] Header semua CSV konsisten dengan jumlah kolom tiap baris
- [x] Semua CSV punya `run_id`
- [x] Baris lama diberi `run_id = legacy`
- [x] `append_rows` menguji pelebaran header tanpa menggeser nilai lama
- [x] Script benchmark bisa di-import (`py_compile` + import OK)
- [x] Tidak ada lagi penulisan header manual yang mencampur skema

---

## Berikutnya (Tahap 4)

1. Arahkan uji HA ke HAProxy (`15001` baca, `15000` tulis).
2. Tambah listener `postgres_read_any:15002`.
3. Naikkan sampel ke ≥1.000 per fase dan hitung p50/p95/p99 per fase.
4. Write probe nyata + verifikasi setelah recovery.
5. Perbaiki uji MongoDB (URI host, primary discovery) dan ClickHouse (write asli).
