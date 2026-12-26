-- Add the BM25 (pg_search) indexes (ytac.views._BM25) to the EXISTING matviews of a live database,
-- without a view rebuild and without blocking reads or the nightly refresh. Needs the pg_search
-- extension in this database first (superuser: CREATE EXTENSION pg_search CASCADE; its library must be
-- in shared_preload_libraries). Run as the matviews' owner, outside a transaction:
--
--   psql -d ytac -f scripts/build_bm25_indexes.sql
--
-- Measured on a production-size copy (2026-11-25): mv_video 34 s, 191 MB; the others under a second.
-- A failed CONCURRENTLY build leaves an INVALID index: the check at the end lists it; DROP INDEX it and
-- run this again. tests/test_views_ddl.py keeps these statements identical to views._BM25.
\set ON_ERROR_STOP on
\timing on

SELECT count(*) > 0 AS has_pg_search FROM pg_extension WHERE extname = 'pg_search' \gset
\if :has_pg_search
\else
    \echo 'pg_search is not installed in this database: CREATE EXTENSION pg_search CASCADE (superuser) first'
    \quit
\endif
SET statement_timeout = 0;
SET maintenance_work_mem = '1GB';

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mv_video_bm25 ON mv_video USING paradedb (
        id,
        (title::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (description::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (source_title::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (category::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        ((tags::text)::pdb.unicode_words('alias=tags', 'ascii_folding=true', 'stemmer=english')),
        (extractor_data::pdb.literal),
        (source_extractor_data::pdb.literal),
        published,
        view_count
    );

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mv_channel_bm25 ON mv_channel USING paradedb (
        id,
        (title::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (description::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (uploader_id::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (extractor_data::pdb.literal)
    );

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mv_playlist_bm25 ON mv_playlist USING paradedb (
        id,
        (title::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (description::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (hashid::pdb.literal),
        public
    );

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_mv_altcen_user_bm25 ON mv_altcen_user USING paradedb (
        id,
        (username::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        (description::pdb.unicode_words('ascii_folding=true', 'stemmer=english')),
        public
    );

SELECT c.relname AS index, i.indisvalid AS valid, pg_size_pretty(pg_relation_size(c.oid)) AS size
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE c.relname LIKE 'ix_mv_%_bm25'
ORDER BY 1;
