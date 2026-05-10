-- PostgreSQL initialization script.
-- Runs once when the Docker container is first created (volume is empty).
-- Order matters: create extensions before any table that uses them.

-- UUID generation (used for all primary keys)
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Vector similarity search (Phase 3: pgvector semantic memory)
-- The pgvector/pgvector Docker image already has this compiled
CREATE EXTENSION IF NOT EXISTS "vector";

-- Full-text search trigrams (used for fuzzy name/category matching)
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- For encrypted column storage (Phase 1+: PII encryption)
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- Log that initialization completed
DO $$
BEGIN
    RAISE NOTICE 'Database extensions initialized successfully';
END $$;
