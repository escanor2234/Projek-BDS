# Replikasi database lokal

Jalankan `docker compose up -d`, lalu cek `docker compose ps -a`. Gunakan
`.env` dengan pengaturan MongoDB, ClickHouse, dan PostGIS yang sudah ada.
`mongodb-key` dan `mongodb-init` adalah layanan sekali jalan: `Exited (0)`
berarti berhasil. Volume database lama tetap digunakan; jangan pakai
`docker compose down -v` jika data perlu disimpan.

## PostgreSQL / PostGIS

`postgres` adalah primary untuk baca/tulis. `postgres-replica` adalah standby
baca-saja dengan streaming replication asinkron. Dari host, gunakan
`127.0.0.1:${POSTGRES_PORT}` untuk primary dan `127.0.0.1:5433` untuk standby
(bisa diubah lewat `POSTGRES_REPLICA_PORT`). Di jaringan Compose, keduanya
menggunakan port `5432` dengan nama service masing-masing.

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
dari backup baru. Jangan hapus volume `postgres_data` milik primary.

## MongoDB

Replica set `rs0` berisi tiga node. `mongodb` diprioritaskan sebagai primary,
tetapi salah satu secondary bisa menjadi primary setelah pemilihan ulang.
Untuk aplikasi di jaringan Compose, pakai URI berikut (encode kredensial
jika mengandung karakter khusus):

```text
mongodb://USER:PASSWORD@mongodb:27017,mongodb-2:27017,mongodb-3:27017/?replicaSet=rs0&authSource=admin
```

Untuk aplikasi di host, `127.0.0.1:${MONGO_PORT}` dengan `directConnection=true`
cocok untuk inspeksi node pertama, bukan untuk failover otomatis, karena
alamat anggota yang diumumkan replica set hanya tersedia di jaringan Docker.

## ClickHouse

Cluster `gbif` terdiri dari satu shard, dua replika, dan satu Keeper. Dari
host, gunakan port dari `.env` untuk node pertama (HTTP `8123`, native `9000`
secara umum) dan HTTP `8124` / native `9001` untuk node kedua. Port node kedua
bisa diatur dengan `CLICKHOUSE_HTTP_PORT_2` dan `CLICKHOUSE_NATIVE_PORT_2`.

Buat tabel di kedua node dengan `ON CLUSTER gbif` dan gunakan engine replikasi.
Contoh (ganti `nama_database` dengan nilai `CLICKHOUSE_DB`):

```sql
CREATE TABLE nama_database.contoh ON CLUSTER gbif (id UInt64)
ENGINE = ReplicatedMergeTree('/clickhouse/tables/{shard}/nama_database/contoh', '{replica}')
ORDER BY id;
```

Tabel `MergeTree` lama tidak otomatis direplikasi. Setup ini untuk demo lokal:
semua container berbagi satu host, dan Keeper hanya punya satu anggota.
