#!/usr/bin/env bash
# Executed by the official PostgreSQL entrypoint on FIRST initialization only.
# LF line endings required. Business migrations are a separate implementation step.
set -eu

: "${RAG_APP_PASSWORD:?missing RAG_APP_PASSWORD}"
: "${RAG_WORKER_PASSWORD:?missing RAG_WORKER_PASSWORD}"
: "${RAG_MIGRATOR_PASSWORD:?missing RAG_MIGRATOR_PASSWORD}"

psql --no-psqlrc --set ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv db_name POSTGRES_DB
\getenv app_password RAG_APP_PASSWORD
\getenv worker_password RAG_WORKER_PASSWORD
\getenv migrator_password RAG_MIGRATOR_PASSWORD
CREATE EXTENSION IF NOT EXISTS vector;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON DATABASE :"db_name" FROM PUBLIC;

CREATE ROLE rag_app LOGIN PASSWORD :'app_password';
CREATE ROLE rag_worker LOGIN PASSWORD :'worker_password';
CREATE ROLE rag_migrator LOGIN PASSWORD :'migrator_password';
GRANT CONNECT ON DATABASE :"db_name" TO rag_app, rag_worker, rag_migrator;
GRANT USAGE ON SCHEMA public TO rag_app, rag_worker, rag_migrator;

CREATE SCHEMA app AUTHORIZATION rag_migrator;
CREATE SCHEMA rag_vectors AUTHORIZATION rag_migrator;
CREATE SCHEMA checkpoints AUTHORIZATION rag_migrator;
GRANT USAGE ON SCHEMA app, rag_vectors, checkpoints TO rag_app, rag_worker;

ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA app
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rag_app, rag_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA app
  GRANT USAGE, SELECT ON SEQUENCES TO rag_app, rag_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA rag_vectors
  GRANT SELECT ON TABLES TO rag_app;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA rag_vectors
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rag_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA rag_vectors
  GRANT USAGE, SELECT ON SEQUENCES TO rag_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA checkpoints
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO rag_app, rag_worker;
ALTER DEFAULT PRIVILEGES FOR ROLE rag_migrator IN SCHEMA checkpoints
  GRANT USAGE, SELECT ON SEQUENCES TO rag_app, rag_worker;
SQL
