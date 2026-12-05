# Insight & Analisis Sementara — BioTrack Hybrid Storage

> Dokumen kerja untuk persiapan presentasi.
> Sumber angka: `benchmark/results/*.csv` (PostgreSQL, MongoDB, ClickHouse) pada skala 300K / 600K / 900K.
> Status: **sementara** — belum ada repeat run, belum ada uji konkurensi, dan E6 belum dieksekusi.

---

## 1. Lima insight utama

### Insight 1 — Tidak ada pemenang tunggal

| Dimensi       | Pemenang             | Selisih                                      |
| ------------- | -------------------- | -------------------------------------------- |
| Ingest (E1)   | ClickHouse           | 10,9x vs PostgreSQL · 24,3x vs MongoDB      |
| Agregasi (E4) | ClickHouse           | 120x vs PostgreSQL · 65x vs MongoDB         |
| Filter (E3)   | ClickHouse           | stabil < 25 ms di semua skala                |
| Lookup (E2)   | PostgreSQL / MongoDB | ClickHouse 7,5x lebih lambat dari PostgreSQL |
| Disk (E7)     | ClickHouse           | 14,5x lebih hemat dari MongoDB               |
| RAM (E7)      | PostgreSQL           | ClickHouse 674 MiB vs PostgreSQL 418 MiB     |
| HA baca (E8)  | PostgreSQL + HAProxy | 0% error                                     |

**Implikasi:** klaim "database X paling cepat" selalu bisa dibantah dengan memilih beban kerja lain. Yang valid adalah pemetaan beban kerja ke mesin.

---

### Insight 2 — Performa ditentukan oleh kecocokan layout dengan pola akses

Bukti terkuat ada di dalam ClickHouse sendiri:

| Query                                   | 300K → 900K     | Perubahan | Penyebab                         |
| --------------------------------------- | ---------------- | --------- | -------------------------------- |
| E3 filter (pakai partition + sort key)  | 16,6 → 18,5 ms  | +11%      | partition pruning + skip granula |
| E2 lookup (tidak pakai prefix sort key) | 12,3 → 104,8 ms | +753%     | scan granula                     |

Mesin sama, hasil bertolak belakang. Artinya **partition key dan sort key adalah variabel performa sebesar engine-nya**.

> Kalimat presentasi: "Yang membuat ClickHouse cepat bukan hanya columnar, tetapi karena partisi dan urutan kolomnya cocok dengan query. Begitu tidak cocok, ia melambat 8 kali."

---

### Insight 3 — Biaya ingest dan biaya baca berbanding terbalik

ClickHouse unggul saat menulis dan membaca massal, tetapi kalah saat membaca satu baris. Pola ini konsisten di semua skala.

Trade-off struktural:

- Optimasi untuk **scan**: kompresi tinggi, baca per kolom, batch besar → lookup tunggal mahal.
- Optimasi untuk **row access**: indeks presisi, halaman baris → scan massal mahal.

Inilah dasar teknis mengapa arsitektur hybrid dipilih, bukan sekadar mengikuti tren.

---

### Insight 4 — Fleksibilitas MongoDB dibayar lewat indeks, bukan dokumen

| Skala | Data logis | Storage   | Index               | Total disk |
| ----- | ---------- | --------- | ------------------- | ---------- |
| 300K  | 187,96 MB  | 48,20 MB  | **84,77 MB**  | 132,96 MB  |
| 900K  | 564,14 MB  | 149,64 MB | **189,34 MB** | 338,98 MB  |

- Dokumen terkompresi: 564 MB → 150 MB (sekitar 3,8x).
- **56–64% disk habis untuk indeks.**

**Analisis:** MongoDB mahal bukan karena menyimpan JSON, tetapi karena tiga indeks (unique `gbif_id`, compound `event_year + dataset_key`, `2dsphere`). Indeks itulah yang membuat E2 dan E5 cepat — jadi biaya disk adalah harga dari kecepatan lookup.

---

### Insight 5 — Replikasi asinkron membeli ketersediaan dengan lag, bukan dengan error

E8: failover **3,8–4,9 detik**, **0% error**, latency transisi sekitar 1,45 detik.

**Analisis:** HAProxy mendeteksi node mati lewat health check lalu mengalihkan trafik baca. Karena yang diuji adalah baca, tidak ada transaksi hilang. Namun:

- replikasi **asinkron** berarti baca bisa tertinggal (stale read);
- failover **tulis** belum otomatis.

Klaim yang benar: *read availability terjaga*, bukan *sistem highly available penuh*.

---

## 2. Analisis mekanisme (kenapa angkanya begitu)

### E1 — Mengapa ClickHouse 10–24x lebih cepat menulis

1. **Batch columnar**: 50.000 baris ditulis sebagai kolom terkompresi, bukan 50.000 insert baris.
2. **Tanpa constraint berat**: tidak ada FK, trigger, atau WAL relasional per baris.
3. **Kompresi saat tulis**: data langsung dipadatkan sehingga I/O lebih kecil.

Sebaliknya:

- **PostgreSQL** menanggung FK ke `taxa`/`datasets`, empat indeks, partisi, dan WAL.
- **MongoDB** menanggung tiga indeks + replikasi ke tiga node.

**Insight turunan:** selisih E1 sebagian besar adalah **biaya jaminan** (integritas & indeks), bukan semata kecepatan mesin.

### E1 lanjutan — Load sekali vs append tiga kali (ClickHouse)

| Cara                            | Waktu             |
| ------------------------------- | ----------------- |
| 900K dari nol                   | **21,99 s** |
| 3x append (16,02 + 7,28 + 7,71) | **31,01 s** |

Append bertahap **41% lebih mahal** daripada satu load besar. Setiap batch membuat part baru; merge dan metadata menumpuk.

**Insight operasional:** untuk backfill besar, satu batch besar lebih efisien daripada banyak batch kecil.

### E2 — Mengapa row store menang

- **PostgreSQL**: B-tree pada `(gbif_id, event_year)` → langsung ke halaman baris.
- **MongoDB**: unique index `gbif_id` → satu dokumen, konsisten 2,8–4,2 ms.
- **ClickHouse**: sparse index per 8.192 baris → tetap membaca granula, lalu menyusun ulang baris dari banyak kolom.

**Insight:** ClickHouse bukan "lambat", tetapi **resolusinya kasar** — cocok untuk blok besar, tidak untuk satu baris.

### E3 — Mengapa MongoDB memburuk 12x

- Indeks `(event_year, dataset_key)` tidak memuat predikat taksonomi → selektivitas rendah.
- Filter taksonomi akhirnya menyentuh banyak dokumen.
- Dokumen harus dideserialisasi untuk mengecek field.

Sementara ClickHouse:

- partisi tahun memangkas ruang;
- sort key `(kingdom, species, ...)` membuat filter taksonomi kontigu;
- hanya kolom terpilih yang dibaca.

**Insight:** NoSQL tidak otomatis cepat untuk filter; ia cepat bila indeksnya cocok.

### E4 — Mengapa selisih sampai 120x

- ClickHouse: `count()` dan `sum()` dijalankan vektor per blok kolom, tanpa join.
- PostgreSQL: scan baris + join `taxa` + agregasi.
- MongoDB: aggregation pipeline + deserialisasi dokumen.

**Insight:** pada agregasi, biaya sebenarnya adalah **jumlah byte yang harus dibaca dan diurai**, bukan jumlah baris. Columnar meminimalkan keduanya.

### E5 — Mengapa PostgreSQL anomali

Angka radius 50 km Yogyakarta: 3.765 → 4.756 → **2.799 ms** (turun di 900K).

Pola tidak monoton berarti kemungkinan besar **bukan karakteristik mesin**. Kandidat penyebab:

1. Query plan berubah (seq scan vs index scan) saat statistik berubah.
2. GiST tidak terpakai karena tipe/ekspresi kolom.
3. Efek cache pada run 900K.

**Insight sementara:** hasil E5 **belum dapat dipakai** untuk menyimpulkan PostGIS kalah. Yang valid baru: MongoDB `2dsphere` konsisten (78 → 950 ms).

### E7 — Mengapa ClickHouse hanya 23 MB

1. Kompresi per kolom (nilai mirip berdampingan).
2. `LowCardinality` → dictionary, bukan string berulang.
3. Tipe minimal (`UInt8` untuk bulan, `UInt16` untuk tahun).
4. Index sparse → metadata index kecil.

**Trade-off:** RAM 674 MiB. ClickHouse menukar RAM untuk kecepatan dan disk.

### E8 — Mengapa 0% error

Beban yang diuji adalah baca, dan HAProxy punya dua backend. Saat primary mati:

1. Health check gagal.
2. Trafik dialihkan ke replica.
3. Request berjalan menunggu sekitar 1,4 detik lalu sukses.

**Insight:** 0% error di sini berarti retry/routing berhasil, bukan berarti tidak ada downtime sama sekali.

---

## 3. Hipotesis: terbukti atau gugur

| Hipotesis awal                          | Status                                | Bukti                                            |
| --------------------------------------- | ------------------------------------- | ------------------------------------------------ |
| Satu database cukup untuk semua beban   | **Gugur**                       | tidak ada mesin yang menang di semua E           |
| Columnar selalu lebih cepat             | **Gugur**                       | E2: ClickHouse 7,5x lebih lambat dari PostgreSQL |
| NoSQL paling cepat untuk data fleksibel | **Sebagian**                    | E2/E5 ya, E3 tidak (342 ms)                      |
| Partisi + sort key menaikkan performa   | **Terbukti**                    | E3 stabil 16 → 18 ms                            |
| Denormalisasi mempercepat analitik      | **Terbukti**                    | E4 7,7 ms tanpa join                             |
| Replikasi menambah throughput tulis     | **Tidak terbukti**              | E1 MongoDB 1.600 rec/s, lebih rendah             |
| Hybrid lebih tepat untuk beban campuran | **Terbukti secara operasional** | API + dashboard memakai tiga mesin sekaligus     |

---

## 4. Tingkat keyakinan temuan

| Temuan                                 | Keyakinan                | Alasan                                       |
| -------------------------------------- | ------------------------ | -------------------------------------------- |
| ClickHouse unggul di ingest & agregasi | **Tinggi**         | selisih 10–120x, jauh di atas noise         |
| Row store unggul di lookup             | **Tinggi**         | konsisten di 3 skala, 3 mesin                |
| ClickHouse paling hemat disk           | **Tinggi**         | 23 vs 277/339 MB, beda orde                  |
| ClickHouse RAM tertinggi               | **Sedang**         | 674 vs 609 MB, selisih tipis                 |
| MongoDB tertekan di filter 900K        | **Sedang**         | tren jelas, tetapi baru satu run             |
| PostGIS kalah di spatial               | **Rendah**         | angka tidak monoton → indikasi masalah plan |
| E6 sinkronisasi layak                  | **Belum ada data** | CSV kosong                                   |
| Skalabilitas di atas 900K              | **Rendah**         | belum diuji, belum ada konkurensi            |

**Aturan praktis:** selisih di bawah ±10% jangan dijadikan klaim (contoh: ClickHouse 600K 41.231 vs 900K 38.911 rec/s — bisa noise). Selisih 2x ke atas baru layak disebut.

---

## 5. Implikasi arsitektur (rekomendasi sementara)

| Kebutuhan aplikasi                   | Arahkan ke                                                         | Alasan                         |
| ------------------------------------ | ------------------------------------------------------------------ | ------------------------------ |
| Dashboard analitik, tren, rekap      | **ClickHouse**                                               | 7,7 ms, stabil, hemat disk     |
| Detail record saat user klik         | **PostgreSQL / MongoDB**                                     | 2–4 ms vs 105 ms              |
| Pencarian/filter taksonomi           | **ClickHouse**                                               | stabil < 25 ms                 |
| Metadata tambahan yang tidak seragam | **MongoDB**                                                  | fleksibel tanpa null bloat     |
| Sumber kebenaran & transaksi         | **PostgreSQL**                                               | 3NF, FK, ACID                  |
| Spasial                              | **MongoDB 2dsphere** (sementara), PostGIS setelah verifikasi | E5 belum konklusif             |
| Ketersediaan baca                    | **PostgreSQL + HAProxy**                                     | 0% error, failover sekitar 4 s |

**Pola akhir:** write once ke PostgreSQL sebagai source of truth → fan-out ke ClickHouse (analitik) dan MongoDB (metadata). Ini juga alasan E6 (outbox) dirancang.

---

## 6. Batasan: yang belum boleh diklaim

1. **"PostGIS kalah untuk spatial"** → belum; angkanya anomali.
2. **"ClickHouse tidak bisa lookup"** → bisa, hanya tidak efisien (105 ms masih acceptable untuk sebagian use case).
3. **"Sistem highly available penuh"** → baru baca; tulis belum failover otomatis.
4. **"Hasil berlaku sampai jutaan record"** → baru 900K, tanpa konkurensi.
5. **"Angka reproducible persis"** → belum ada repeat run/stddev, dan tiap database diukur di laptop berbeda.
6. **Definisi throughput E1 belum seragam** → PostgreSQL mencatat waktu kumulatif, MongoDB/ClickHouse mencatat per batch 300K.
7. **Initial load dari nol hanya terekam di ClickHouse** (`E1.2_clean`, `E1.3_clean`).

---

## 7. Tiga kalimat penutup

1. "Tidak ada database yang menang di semua beban kerja; yang menang adalah pemetaan beban kerja ke mesin."
2. "Performa ClickHouse bukan datang dari mereknya, tetapi dari partisi dan sort key yang cocok dengan query — begitu tidak cocok, ia melambat 8 kali."
3. "Arsitektur hybrid bukan kompromi, tetapi cara membayar biaya yang tepat di tempat yang tepat: ClickHouse untuk scan, row store untuk lookup, PostgreSQL untuk kebenaran data."

---

## 8. Rencana verifikasi berikutnya

| Prioritas | Tindakan                                       | Tujuan                           |
| --------- | ---------------------------------------------- | -------------------------------- |
| 1         | Jalankan E6 (1.000 event)                      | mengisi gap sinkronisasi         |
| 2         | `EXPLAIN (ANALYZE, BUFFERS)` query E5        | memastikan GiST terpakai         |
| 3         | Ulangi E2/E3 900K dengan `VACUUM ANALYZE`    | memastikan degradasi bukan bloat |
| 4         | Ulangi benchmark 3x, hitung rata-rata & stddev | mengukur noise                   |
| 5         | Seragamkan definisi throughput E1              | perbandingan adil                |
| 6         | Uji 50–100 client konkuren                    | mendekati beban nyata            |

---

*Dokumen ini disusun dari artefak repo: `benchmark/results/`, `database/*/schema.sql`, `etl/*.py`, `app/api.py`.*
