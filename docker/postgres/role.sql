\getenv replication_password REPLICATION_PASSWORD
SET password_encryption = 'scram-sha-256';

SELECT 'CREATE ROLE gbif_replicator'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'gbif_replicator')
\gexec

ALTER ROLE gbif_replicator WITH LOGIN REPLICATION PASSWORD :'replication_password';
