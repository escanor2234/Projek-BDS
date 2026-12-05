# Tahap 4 — HAProxy & Uji HA (p50/p95/p99 + Downtime 10/20/30 detik)

Tanggal: 5 Desember 2026  
Branch: `fix/schema-raw-and-ha`  
Status: **A1–A3 selesai, hasil final 3 repeat × 500 sampel/fase**

---

## 1. Yang diubah

| File | Perubahan |
|---|---|
| `docker/haproxy/haproxy.cfg` | Ditulis ulang: `stats`, `postgres_rw` (5000), `postgres_ro` (5001) dengan primary backup, `postgres_read_any` (5002) |
| `docker-compose.yml` | Tambah publish `127.0.0.1:15002 -> 5002` |
| `.env`, `.env.example` | Tambah `BIOTRACK_*` port: primary 15432, replica 15433, HAProxy 15000/15001/15002/18404 |
| `infra/haproxy/haproxy.cfg` | Diberi catatan bahwa file ini arsip; yang dipakai `docker/haproxy/haproxy.cfg` |
| `benchmark/run_ha_postgres.py` | Ditulis ulang: lewat HAProxy, per fase, p50/p95/p99, backend tracking, write probe nyata, verifikasi recovery |
| `benchmark/results/postgres_ha_downtime_metrics.csv` | Hasil final: 189 baris (3 run × 63 baris) |
| `benchmark/results/archive/postgres_ha_downtime_metrics_n300.csv` | Arsip hasil preliminary 1 run × 300 sampel |
| `benchmark/results/archive/postgres_ha_downtime_metrics_smoke.csv` | Arsip smoke test 10 detik |

### Topologi HAProxy yang dipakai

| Listener | Port host | Backend | Perilaku |
|---|---:|---|---|
| `postgres_rw` | 15000 | `pg-primary` | tulis/baca ke primary |
| `postgres_ro` | 15001 | `pg-replica`, `pg-primary` backup | replica diutamakan; fallback primary |
| `postgres_read_any` | 15002 | `pg-primary` + `pg-replica` | roundrobin; tetap melayani saat salah satu mati |
| `stats` | 18404 | — | dashboard HAProxy |

Verifikasi awal:

```text
port 15000: recovery=False  occurrences=900,000
port 15001: recovery=True   occurrences=900,000
port 15002: recovery=False  occurrences=900,000
```

---

## 2. Metode pengukuran

### 2.1 Query lookup

```sql
SELECT o.gbif_id, t.scientific_name, o.event_date,
       o.decimal_latitude, o.decimal_longitude,
       pg_is_in_recovery(), inet_server_addr()::text
FROM occurrences o
JOIN taxa t ON t.taxon_key = o.taxon_key
WHERE o.gbif_id = %s
  AND o.event_year = %s;
```

- `event_year` disertakan agar partition pruning aktif.
- Setiap request harus mengembalikan tepat 1 baris.
- Parameter diambil dari 1.000 pasangan `(gbif_id, event_year)` acak dari `data/processed/batch_1_300k.parquet` dengan seed 42.
- `pg_is_in_recovery()` dipakai untuk mencatat backend: `false` = primary, `true` = replica.

### 2.2 Fase dan jumlah sampel

| Fase | Isi |
|---|---|
| `baseline` | sebelum node dimatikan; 500 sampel per listener |
| `during` | saat node mati; ketiga listener berjalan bersamaan sampai durasi downtime habis |
| `recovery` | setelah node hidup; 500 sampel per listener |
| `recovery_write` | retry INSERT setelah recovery + verifikasi primary/replica |

Warm-up 50 request per listener tidak dicatat. Latency diukur dari sebelum `psycopg.connect()` sampai `fetchone()`, jadi **termasuk TCP handshake + autentikasi + query**. Setiap request memakai koneksi baru agar routing HAProxy benar-benar diuji.

Setiap skenario diulang **3 kali**. Angka di laporan adalah **median antar-run**, dengan rentang min–max di dalam tanda kurung.

### 2.3 Percentile

```python
p50, p95, p99 = np.percentile(values, [50, 95, 99], method="linear")
```

- Dihitung **per fase**, tidak digabung.
- Request gagal tidak dimasukkan ke latency; jumlahnya dilaporkan terpisah.
- Jumlah sampel `during` mengikuti durasi downtime; baseline/recovery tepat 500.
- p99 tetap sensitif; karena itu dilaporkan sebagai median + rentang, bukan satu angka.

### 2.4 Write probe saat downtime

Satu INSERT nyata ke `occurrences` + `occurrence_raw`:

```sql
INSERT INTO occurrences (
    gbif_id, taxon_key, dataset_key, event_date, event_year,
    event_month, event_day, decimal_latitude, decimal_longitude,
    state_province, basis_of_record, occurrence_status
) VALUES (
    990000000001, :taxon_key, :dataset_key, DATE '2025-12-05', 2025,
    12, 5, -7.7956, 110.3695, 'DI Yogyakarta',
    'HUMAN_OBSERVATION', 'PRESENT'
) ON CONFLICT (gbif_id, event_year) DO NOTHING;
```

`taxon_key` dan `dataset_key` diambil dari baris yang sudah ada. `occurrence_raw` diisi payload JSON + SHA-256. Setelah recovery, INSERT diulang, lalu diverifikasi di primary dan replica. Probe dibersihkan setelah verifikasi.

---

## 3. Hasil final (3 run × 500 sampel/fase)

Sumber: `benchmark/results/postgres_ha_downtime_metrics.csv` (189 baris).  
Angka di bawah: **median 3 run** dengan **rentang min–max**.

### 3.1 Fase `during`

| Skenario | Downtime | Listener | Sukses/run | Error/run | p50 (ms) | p95 (ms) | p99 (ms) | Write |
|---|---:|---|---:|---:|---|---|---|---|
| primary_down | 10s | rw | 0 | 216 | - | - | - | FAILED_AS_EXPECTED |
| primary_down | 10s | ro | 310 | 0 | 25.52 (24.89–28.31) | 51.93 (46.49–59.71) | 82.57 (75.66–97.92) | |
| primary_down | 10s | any | 219 | 2 | 26.02 (23.72–26.85) | 47.79 (42.89–67.28) | 107.15 (45.47–129.88) | |
| primary_down | 20s | rw | 0 | 599 | - | - | - | FAILED_AS_EXPECTED |
| primary_down | 20s | ro | 511 | 0 | 30.17 (25.82–32.97) | 70.91 (50.84–72.49) | 117.79 (94.52–181.14) | |
| primary_down | 20s | any | 447 | 1 | 30.41 (26.11–32.79) | 82.43 (50.00–89.31) | 129.35 (100.48–197.01) | |
| primary_down | 30s | rw | 0 | 932 | - | - | - | FAILED_AS_EXPECTED |
| primary_down | 30s | ro | 922 | 0 | 27.41 (26.99–29.43) | 56.44 (54.19–65.83) | 116.71 (94.02–163.72) | |
| primary_down | 30s | any | 828 | 2 | 26.93 (26.47–29.02) | 52.68 (51.21–68.20) | 103.36 (95.59–142.27) | |
| replica_down | 10s | rw | 308 | 0 | 26.22 (25.66–29.64) | 51.32 (49.75–65.21) | 97.40 (88.19–115.24) | SUCCESS |
| replica_down | 10s | ro | 241 | 1 | 26.67 (26.54–28.37) | 51.36 (47.39–59.92) | 91.68 (61.17–93.40) | |
| replica_down | 10s | any | 176 | 2 | 28.06 (27.56–29.39) | 60.56 (47.96–62.05) | 93.14 (68.09–112.72) | |
| replica_down | 20s | rw | 419 | 0 | 37.87 (29.03–39.70) | 102.47 (65.93–110.78) | 143.64 (127.55–174.52) | SUCCESS |
| replica_down | 20s | ro | 369 | 1 | 41.08 (28.61–41.99) | 92.66 (60.64–132.52) | 151.72 (129.67–203.60) | |
| replica_down | 20s | any | 374 | 1 | 40.68 (28.65–40.99) | 89.69 (62.22–114.70) | 146.20 (144.14–169.85) | |
| replica_down | 30s | rw | 924 | 0 | 27.76 (27.19–30.69) | 56.84 (50.87–60.71) | 105.96 (98.75–111.75) | SUCCESS |
| replica_down | 30s | ro | 855 | 2 | 26.65 (26.18–30.01) | 52.46 (47.53–59.45) | 99.23 (72.49–108.74) | |
| replica_down | 30s | any | 889 | 1 | 26.80 (26.79–29.81) | 51.51 (50.37–57.41) | 94.41 (86.39–106.79) | |

Catatan: pada `primary_down`, `rw` memang tidak punya latency karena semua request gagal. `Error/run` adalah median jumlah error per run.

### 3.2 Fase `recovery` dan `recovery_write`

| Skenario | Downtime | Recovery wait (s) | Replication wait (s) | Write | Write latency (ms) | Verified P/R |
|---|---:|---|---:|---|---:|---|
| primary_down | 10s | 0.547 (0.532–0.571) | 0.592 (0.587–2.661) | SUCCESS | 102.82 (50.62–405.03) | true / true |
| primary_down | 20s | 0.551 (0.540–0.575) | 1.121 (0.577–3.698) | SUCCESS | 53.71 (52.16–94.76) | true / true |
| primary_down | 30s | 0.551 (0.539–0.557) | 2.682 (0.559–3.731) | SUCCESS | 60.75 (52.09–66.89) | true / true |
| replica_down | 10s | 0.558 (0.547–0.558) | 0.034 (0.021–0.044) | SUCCESS | 51.19 (45.72–92.46) | true / true |
| replica_down | 20s | 0.593 (0.541–0.594) | 0.029 (0.025–0.041) | SUCCESS | 70.23 (42.06–78.00) | true / true |
| replica_down | 30s | 0.578 (0.533–0.597) | 0.031 (0.022–0.051) | SUCCESS | 47.79 (38.64–49.63) | true / true |

Catatan penting untuk `recovery` jalur `rw`:

- Setelah primary hidup, HAProxy masih butuh waktu `rise 2` untuk menandai primary sehat.
- Pada `primary_down 10s`, median 5 error/run (satu run 31 error) di 500 request `rw`.
- Pada `primary_down 30s`, median 0 error, tetapi satu run 47 error.
- Jalur `ro` dan `any` pada fase recovery: 0 error.
- Write recovery memakai retry, sehingga tetap `SUCCESS` dan terverifikasi.

---

## 4. Temuan

1. **Baca tetap tersedia saat primary mati.**
   - `15001` (RO) melayani 100% request ke replica; **0 error di 3 run × 3 durasi**.
   - `15002` (read-any) hanya kehilangan **1–2 request** saat transisi, lalu pindah ke replica.
   - p50 median 25,5–30,2 ms; p95 51,9–70,9 ms; p99 82,6–117,8 ms (median antar-run).

2. **Tulis ke primary gagal saat primary mati.**
   - `write during` = `FAILED_AS_EXPECTED` di semua 3 run untuk 10/20/30 detik.
   - Ini temuan yang benar: belum ada write failover otomatis.

3. **Tulis tetap sukses saat replica mati.**
   - Primary masih hidup; INSERT berhasil di semua 3 run.
   - Setelah replica hidup, baris probe terverifikasi di replica.

4. **Setelah recovery, tulis berhasil dan tereplikasi.**
   - Primary siap ~0,55 detik setelah `start`.
   - Replica kembali `streaming`: median 0,59 s (10s), 1,12 s (20s), 2,68 s (30s); rentang 0,56–3,73 s.
   - `verified_primary=true`, `verified_replica=true` di semua skenario.

5. **Ada jendela transisi di jalur tulis saat recovery.**
   - HAProxy `rise 2` berarti beberapa request `15000` masih bisa gagal setelah container hidup.
   - Terlihat 0–47 error dari 500 request recovery `rw`, tergantung run.
   - Retry write menyelesaikannya; jangan klaim "langsung 100% sehat".

6. **Failover time bervariasi 0,03–4,20 detik.**
   - `read-any` pada primary down: ~2,06–2,09 detik (health check fall).
   - `ro` pada replica down: 2,08–4,20 detik (termasuk waktu `docker compose stop`).
   - Jika HAProxy sudah menandai node down sebelum sampling, sukses pertama bisa ~0,03 detik.
   - Tulis metodologinya: diukur dari `docker compose stop` selesai sampai sukses pertama.

7. **p99 masih punya noise.**
   - Contoh `primary_down 20s RO`: median 117,8 ms, rentang 94,5–181,1 ms.
   - Karena itu laporan memakai **median + rentang**, bukan satu angka p99.

---

## 5. Batasan (jujur untuk laporan)

1. **3 run × 500 sampel/fase**, bukan 3 × 1.000. p99 sudah lebih stabil, tetapi belum final sempurna.
2. **Koneksi baru per request**; latency termasuk TCP + auth. Jika ingin murni query, pakai connection pool dan sebutkan bedanya.
3. **Tanpa konkurensi tinggi.** Saat downtime, tiga listener berjalan paralel (3 koneksi), tetapi bukan uji 50–100 client.
4. **Write probe hanya 1 baris** sesuai permintaan reviewer; bukan uji throughput tulis.
5. **Failover time tergantung waktu stop Docker**, seperti dijelaskan di atas.
6. **Belum ada write failover otomatis.** Jangan klaim "highly available penuh".
7. **p99 tetap sensitif**; laporkan median + rentang, bukan hanya satu nilai.

---

## 6. Klaim yang boleh dipakai

- "Saat primary mati, jalur baca HAProxy (`15001`/`15002`) tetap melayani; `15001` 0 error pada 3 run × 10/20/30 detik."
- "Saat primary mati, INSERT ke `15000` gagal 100%; ini menunjukkan belum ada write failover."
- "Saat replica mati, jalur baca `15001` fallback ke primary dan tulis tetap sukses."
- "Setelah primary hidup, INSERT berhasil dan terverifikasi di primary serta replica; replica kembali streaming dalam median 0,59–2,68 detik (rentang 0,56–3,73 detik)."
- "p50/p95/p99 per fase dari 3 run × 500 sampel, koneksi baru per request, metode NumPy linear, dilaporkan sebagai median + rentang."

## 7. Yang belum boleh diklaim

- "Sistem highly available penuh."
- "Failover tulis otomatis."
- "p99 = satu angka pasti" tanpa rentang.
- "Zero downtime" — ada 1–2 error transisi di `read-any`, kegagalan tulis saat primary mati, dan 0–47 error transisi recovery di `rw`.
- "Langsung sehat setelah start" — HAProxy masih butuh `rise 2`.

---

## 8. Perintah reproduksi

```powershell
# HAProxy + PostgreSQL
docker compose up -d haproxy

# Satu run lengkap (baseline + primary_down + replica_down 10/20/30)
.venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario all --samples 500 --warmup 50

# Ulangi 3 kali (contoh loop PowerShell)
1..3 | ForEach-Object {
    .venv\Scripts\python.exe benchmark\run_ha_postgres.py --scenario all --samples 500 --warmup 50
    Start-Sleep -Seconds 10
}
```

---

## 9. Berikutnya

1. **Tahap B** — migration schema: flag imputasi, `raw_payload_hash`, `reconstruction_audit`, view `v_occurrence_source`.
2. **Tahap C** — masukkan tabel di atas ke laporan; ganti angka E8 lama (`correctness=25`, tanpa p99).
3. Opsional: ulangi 3× dengan `--samples 1000` jika butuh p99 yang lebih ketat.
