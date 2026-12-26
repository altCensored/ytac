-- Build the video trigram indexes (db.VIDEO_TRGM_DDL) on a live database without blocking writes,
-- before upgrading ytac to schema v29. The v28 -> v29 migration then finds them and does nothing.
--
--   psql service=ytac-www-rw -f scripts/build_trgm_indexes.sql
--
-- Run outside a transaction (psql's default autocommit; CONCURRENTLY refuses a transaction block).
-- Each build can take many minutes on the 4.8M-row video table; description is last and longest.
-- A build that fails leaves an INVALID index: the check at the end lists it; DROP INDEX
-- CONCURRENTLY it and run this file again.
\set ON_ERROR_STOP on
\timing on

CREATE EXTENSION IF NOT EXISTS pg_trgm;
SET maintenance_work_mem = '2GB';
SET statement_timeout = 0;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_video_title_trgm ON video USING gin (title gin_trgm_ops);
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_video_tags_trgm ON video USING gin ((CAST(tags AS TEXT)) gin_trgm_ops);
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_video_description_trgm ON video USING gin (description gin_trgm_ops);

SELECT c.relname AS index, i.indisvalid AS valid, pg_size_pretty(pg_relation_size(c.oid)) AS size
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE c.relname IN ('ix_video_title_trgm', 'ix_video_tags_trgm', 'ix_video_description_trgm')
ORDER BY 1;
