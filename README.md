# Replikasi database lokal

Jalankan `docker compose up -d`, lalu cek `docker compose ps -a`. Gunakan
`.env` dengan `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`,
`MONGO_INITDB_ROOT_USERNAME`, `MONGO_INITDB_ROOT_PASSWORD`, `CLICKHOUSE_DB`,
`CLICKHOUSE_USER`, dan `CLICKHOUSE_PASSWORD`. `postgres-replication-init`,
`mongodb-key`, `mongodb-init`, dan `clickhouse-init` adalah layanan sekali
jalan: `Exited (0)` berarti berhasil.

`docker-compose.yml` memakai proyek `biotrack-replicated` dengan volume dan
port terpisah dari stack lama. Jangan mengubah nama proyek ke nama stack lama.
Data lama tidak dimigrasikan otomatis. Jangan menjalankan `docker compose down -v`
jika data pada stack baru perlu disimpan. Port di bawah hanya dipublikasikan
ke localhost. Dataset yang tersedia dipasang hanya untuk dibaca; tidak ada
impor otomatis atau sinkronisasi antara ketiga jenis database.

## PostgreSQL / PostGIS

`pg-primary` adalah primary untuk baca/tulis. `pg-replica` adalah standby
baca-saja dengan streaming replication asinkron. Dari host, gunakan
`127.0.0.1:15432` untuk primary dan `127.0.0.1:15433` untuk standby.
HAProxy menyediakan jalur baca/tulis di `15000`, baca-saja di `15001`, dan
statistik di `http://127.0.0.1:18404/stats`. Di jaringan Compose, kedua
node PostgreSQL menggunakan port `5432` dengan nama service masing-masing.

`postgres-replication-init` membuat akun replikasi dengan password acak dan
berhenti dengan `Exited (0)` jika berhasil. Standby mengisi volume terpisah
sekali dengan `pg_basebackup`, lalu menyalin perubahan dari WAL.

Untuk mengecek replikasi, jalankan kueri berikut di primary:

```sql
SELECT application_name, state, sync_state FROM pg_stat_replication;
```

Status normal adalah `postgres-replica | streaming | async`. Di standby,
`SELECT pg_is_in_recovery();` seharusnya mengembalikan `true`.

Tidak ada failover otomatis. Jika primary gagal, transaksi yang belum tersalin
mungkin hilang. Primary menyisakan setidaknya 256 MB WAL untuk standby; jika
standby tertinggal dan WAL yang dibutuhkan sudah terhapus, buat ulang standby
dari backup baru. Jangan hapus volume `pg_primary_data` milik primary.

## MongoDB

Replica set `rs0` berisi tiga node. `mongodb` diprioritaskan sebagai primary,
tetapi salah satu secondary bisa menjadi primary setelah pemilihan ulang.
Untuk aplikasi di jaringan Compose, pakai URI berikut (encode kredensial
jika mengandung karakter khusus):

```text
mongodb://USER:PASSWORD@mongodb:27017,mongodb-2:27017,mongodb-3:27017/?replicaSet=rs0&authSource=admin
```

Untuk aplikasi di host, `127.0.0.1:37017` dengan `directConnection=true`
cocok untuk inspeksi node pertama, bukan untuk failover otomatis, karena
alamat anggota yang diumumkan replica set hanya tersedia di jaringan Docker.

## ClickHouse

Cluster `gbif` terdiri dari satu shard, dua replika, dan satu Keeper. Dari
host, gunakan HTTP `18123` / native `19000` untuk node pertama dan HTTP `18124`
/ native `19001` untuk node kedua. Jika perlu mengganti port host, lihat
variabel `BIOTRACK_*_PORT` di `docker-compose.yml`.

`clickhouse-init` membuat tabel `replication_demo` di kedua node. Untuk tabel
proyek, buat skema di kedua node dengan `ON CLUSTER gbif` dan gunakan engine
replikasi. Contoh (ganti `nama_database` dengan nilai `CLICKHOUSE_DB`):

```sql
CREATE TABLE nama_database.contoh ON CLUSTER gbif (id UInt64)
ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/nama_database/contoh', '{replica}')
ORDER BY id;
```

Tabel `MergeTree` lama tidak otomatis direplikasi. Setup ini untuk demo lokal:
semua container berbagi satu host, dan Keeper hanya punya satu anggota.

## Benchmark E8 MongoDB dan ClickHouse

Jalankan dari root proyek saat stack Compose lokal sehat. Tes ini sengaja
mematikan satu node pada satu waktu, jadi dashboard bisa terganggu sementara.
Worker MongoDB dibangun dan dijalankan di jaringan Compose, tanpa akses ke
Docker socket. Probe disimpan di koleksi/tabel khusus yang dibersihkan setelah
tes; tabel observasi dan hasil E8 PostgreSQL tidak diubah.

```powershell
uv run python -m benchmark.run_ha_all --database mongo --scenario primary_down --downtime 10 --runs 1 --samples 50 --output benchmark/results/ha_smoke.csv
uv run python -m benchmark.run_ha_all --database clickhouse --scenario node1_down --downtime 10 --runs 1 --samples 50 --output benchmark/results/ha_smoke.csv
uv run python -m benchmark.run_ha_all
```

Perintah terakhir mencatat tiga run untuk setiap skenario dan durasi 10, 20,
dan 30 detik ke `benchmark/results/ha_downtime_mongo_ch.csv` (dibaca dashboard).
Jendela downtime dihitung setelah `docker compose stop` selesai. Kolom
`stop_s` mencatat waktu perintah itu secara terpisah. P50/P95/P99 hanya
menggunakan baca yang berhasil; waktu sukses baca/tulis di fase `during`
diukur dari awal jendela. Jika baca/tulis tidak berhasil dalam jendela itu,
waktunya kosong. Beban dan jalur klien tidak identik dengan PostgreSQL:
MongoDB dan ClickHouse membaca data probe, bukan data observasi. Tulis
MongoDB memakai majority acknowledgement, sedangkan ClickHouse menerima
tulis pada node aktif dan mengecek replikasinya setelah node kembali.
