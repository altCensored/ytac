import re

from sqlalchemy import text

from ytac import db


SCHEMA_VERSION = 39

# Each entry migrates from version N to N+1, starting at version 2.
# To add a migration: append a function and bump SCHEMA_VERSION.
_CHAIN_START = 2

# Upload logging, shared with import_from_altcen.py. Columns mirror yt-syncac's tables
# (the contract: yt-syncac's UploadAttempt docstring), with TIMESTAMPTZ instead of naive UTC.
# upload_attempt is the live log; ia_upload_log is a frozen archive of altcen's retired table.
UPLOAD_LOG_DDL = [
    """CREATE TABLE IF NOT EXISTS upload_attempt (
        id             SERIAL PRIMARY KEY,
        extractor_id   VARCHAR NOT NULL,
        destination    VARCHAR NOT NULL,
        outcome        VARCHAR NOT NULL,
        error_code     VARCHAR,
        error_detail   TEXT,
        skip_reason    VARCHAR,
        job            VARCHAR NOT NULL,
        ia_user        VARCHAR,
        actual_proxy   VARCHAR,
        started_at     TIMESTAMPTZ NOT NULL,
        finished_at    TIMESTAMPTZ NOT NULL,
        video_duration INTEGER,
        video_filesize BIGINT,
        hostname       VARCHAR,
        uploaded_bytes BIGINT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_upload_attempt_extractor_id ON upload_attempt (extractor_id, finished_at)",
    "CREATE INDEX IF NOT EXISTS ix_upload_attempt_outcome ON upload_attempt (outcome, error_code)",
    "CREATE INDEX IF NOT EXISTS ix_upload_attempt_finished_at ON upload_attempt (finished_at)",
    """CREATE TABLE IF NOT EXISTS ia_upload_log (
        id             SERIAL PRIMARY KEY,
        date           TIMESTAMPTZ NOT NULL,
        extractor_id   VARCHAR NOT NULL,
        log_code       VARCHAR,
        hostname       VARCHAR,
        ip_add         VARCHAR,
        job            VARCHAR,
        "user"         VARCHAR,
        proxy          VARCHAR,
        log_full       VARCHAR,
        video_duration INTEGER,
        ia_status_code VARCHAR,
        video_filesize BIGINT
    )""",
    'CREATE INDEX IF NOT EXISTS ix_ia_upload_log_code_date ON ia_upload_log (log_code, "date")',
    "CREATE INDEX IF NOT EXISTS ix_ia_upload_log_extractor_id ON ia_upload_log (extractor_id)",
]

_MIGRATIONS = [
    '_migrate_v2_to_v3',
    '_migrate_v3_to_v4',
    '_migrate_v4_to_v5',
    '_migrate_v5_to_v6',
    '_migrate_v6_to_v7',
    '_migrate_v7_to_v8',
    '_migrate_v8_to_v9',
    '_migrate_v9_to_v10',
    '_migrate_v10_to_v11',
    '_migrate_v11_to_v12',
    '_migrate_v12_to_v13',
    '_migrate_v13_to_v14',
    '_migrate_v14_to_v15',
    '_migrate_v15_to_v16',
    '_migrate_v16_to_v17',
    '_migrate_v17_to_v18',
    '_migrate_v18_to_v19',
    '_migrate_v19_to_v20',
    '_migrate_v20_to_v21',
    '_migrate_v21_to_v22',
    '_migrate_v22_to_v23',
    '_migrate_v23_to_v24',
    '_migrate_v24_to_v25',
    '_migrate_v25_to_v26',
    '_migrate_v26_to_v27',
    '_migrate_v27_to_v28',
    '_migrate_v28_to_v29',
    '_migrate_v29_to_v30',
    '_migrate_v30_to_v31',
    '_migrate_v31_to_v32',
    '_migrate_v32_to_v33',
    '_migrate_v33_to_v34',
    '_migrate_v34_to_v35',
    '_migrate_v35_to_v36',
    '_migrate_v36_to_v37',
    '_migrate_v37_to_v38',
    '_migrate_v38_to_v39',
]


def run(base):
    version = base._get_config('version')
    if not version:
        base._set_config('version', str(SCHEMA_VERSION))
        return
    v = int(version.value)
    if v == 1:
        raise RuntimeError("Migration from V1 no longer supported")
    fns = [globals()[name] for name in _MIGRATIONS]
    for i, fn in enumerate(fns):
        if v <= _CHAIN_START + i:
            # a migration may rewrite a big table; a per-role statement_timeout must not stop
            # it halfway (each migration commits, so set it again for each)
            base.session.execute(text('SET LOCAL statement_timeout = 0'))
            fn(base)


def _migrate_v2_to_v3(base):
    """Convert all DateTime columns from TIMESTAMP to TIMESTAMPTZ."""
    stmts = [
        "ALTER TABLE video ALTER COLUMN unavailable_date  TYPE TIMESTAMPTZ USING unavailable_date  AT TIME ZONE 'UTC'",
        "ALTER TABLE video ALTER COLUMN live_checked_at   TYPE TIMESTAMPTZ USING live_checked_at   AT TIME ZONE 'UTC'",
        "ALTER TABLE video ALTER COLUMN live_status_since TYPE TIMESTAMPTZ USING live_status_since AT TIME ZONE 'UTC'",
        "ALTER TABLE video ALTER COLUMN oembed_checked_at TYPE TIMESTAMPTZ USING oembed_checked_at AT TIME ZONE 'UTC'",
        "ALTER TABLE video ALTER COLUMN archive_date      TYPE TIMESTAMPTZ USING archive_date      AT TIME ZONE 'UTC'",
        "ALTER TABLE source ALTER COLUMN last_synced      TYPE TIMESTAMPTZ USING last_synced       AT TIME ZONE 'UTC'",
        "ALTER TABLE source ALTER COLUMN next             TYPE TIMESTAMPTZ USING next              AT TIME ZONE 'UTC'",
        "ALTER TABLE source ALTER COLUMN added_date       TYPE TIMESTAMPTZ USING added_date        AT TIME ZONE 'UTC'",
        "ALTER TABLE source ALTER COLUMN unavailable_date TYPE TIMESTAMPTZ USING unavailable_date  AT TIME ZONE 'UTC'",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "3")
    base.session.commit()


def _migrate_v3_to_v4(base):
    """Drop NOT NULL on source.next; replace datetime.min sentinel with NULL.
    The year-1 value is unreadable by psycopg2 when timezone offset pushes it before year 1."""
    base.session.execute(text("ALTER TABLE source ALTER COLUMN next DROP NOT NULL"))
    base.session.execute(text("UPDATE source SET next = NULL WHERE EXTRACT(YEAR FROM next) = 1"))
    base._set_config('version', "4")
    base.session.commit()


def _migrate_v4_to_v5(base):
    """Rename source.next to source.next_sync to avoid shadowing the Python built-in."""
    base.session.execute(text("ALTER TABLE source RENAME COLUMN next TO next_sync"))
    base._set_config('version', "5")
    base.session.commit()


def _migrate_v5_to_v6(base):
    """Add channel metadata and archive state fields to source (interim ytc_* names)."""
    stmts = [
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_publishedat  TIMESTAMPTZ",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_thumbnailurl  TEXT",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_viewcount     BIGINT",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_videocount    INTEGER",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_deleted       BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_archive       BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_partarchive   BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS ytc_latestarchive BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS was_full          BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS was_part          BOOLEAN NOT NULL DEFAULT FALSE",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "6")
    base.session.commit()


def _migrate_v6_to_v7(base):
    """Rename ytc_* source columns to clean names."""
    renames = [
        ("ytc_publishedat",   "published_at"),
        ("ytc_thumbnailurl",  "thumbnail_ytapi"),
        ("ytc_viewcount",     "yt_view_count"),
        ("ytc_videocount",    "yt_video_count"),
        ("ytc_deleted",       "deleted"),
        ("ytc_archive",       "archive_full"),
        ("ytc_partarchive",   "archive_part"),
        ("ytc_latestarchive", "archive_latest"),
        ("was_full",          "archive_full_was"),
        ("was_part",          "archive_part_was"),
    ]
    for old, new in renames:
        base.session.execute(text(f"ALTER TABLE source RENAME COLUMN {old} TO {new}"))
    base._set_config('version', "7")
    base.session.commit()


def _migrate_v7_to_v8(base):
    """Recreate video table with view_count_ac before filesize_approx to fix 8-byte alignment gap."""
    base.session.execute(text("DROP TABLE IF EXISTS content"))
    base.session.execute(text("DROP TABLE IF EXISTS video"))
    base.session.commit()
    db.Base.metadata.create_all(base.engine)
    base._set_config('version', "8")
    base.session.commit()


def _migrate_v8_to_v9(base):
    """Rename video _ia suffix boolean columns to ia_ prefix."""
    renames = [
        ("exists_ia",      "ia_exists"),
        ("novideo_ia",     "ia_novideo"),
        ("restricted_ia",  "ia_restricted"),
        ("loggedin_ia",    "ia_loggedin"),
        ("uploadother_ia", "ia_uploadother"),
        ("dark_ia",        "ia_dark"),
    ]
    for old, new in renames:
        base.session.execute(text(f"ALTER TABLE video RENAME COLUMN {old} TO {new}"))
    base._set_config('version', "9")
    base.session.commit()


def _migrate_v9_to_v10(base):
    """Rename exists_ac/exists_ac_mkv to ac_exists/ac_exists_mkv."""
    base.session.execute(text("ALTER TABLE video RENAME COLUMN exists_ac TO ac_exists"))
    base.session.execute(text("ALTER TABLE video RENAME COLUMN exists_ac_mkv TO ac_exists_mkv"))
    base._set_config('version', "10")
    base.session.commit()


def _migrate_v10_to_v11(base):
    """Remove archive_status/uri/metadata from video; rename yt_* columns to clean names."""
    base.session.execute(text("DROP INDEX IF EXISTS ix_video_archive_status"))
    base.session.execute(text("DROP INDEX IF EXISTS ix_video_archive_metadata_gin"))
    base.session.execute(text("ALTER TABLE video DROP COLUMN IF EXISTS archive_status"))
    base.session.execute(text("ALTER TABLE video DROP COLUMN IF EXISTS archive_uri"))
    base.session.execute(text("ALTER TABLE video DROP COLUMN IF EXISTS archive_metadata"))
    base.session.execute(text("DROP TYPE IF EXISTS archivestatus"))
    base.session.execute(text("ALTER TABLE video RENAME COLUMN yt_limited TO limited"))
    base.session.execute(text("ALTER TABLE video RENAME COLUMN yt_deleted TO deleted"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN yt_created_at TO published_at"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN yt_thumbnail_url TO thumbnail_ytapi"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN yt_view_count TO view_count"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN yt_video_count TO video_count"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN yt_deleted TO deleted"))
    base._set_config('version', "11")
    base.session.commit()


def _migrate_v11_to_v12(base):
    """Rename was_archive_full/part to archive_full_was/archive_part_was."""
    base.session.execute(text("ALTER TABLE source RENAME COLUMN was_archive_full TO archive_full_was"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN was_archive_part TO archive_part_was"))
    base._set_config('version', "12")
    base.session.commit()


def _migrate_v12_to_v13(base):
    """Rename thumbnail → thumbnail_ytdlp on video and source; rename source.created_at → published_at, thumbnail_url → thumbnail_ytapi."""
    base.session.execute(text("ALTER TABLE video RENAME COLUMN thumbnail TO thumbnail_ytdlp"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN thumbnail TO thumbnail_ytdlp"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN created_at TO published_at"))
    base.session.execute(text("ALTER TABLE source RENAME COLUMN thumbnail_url TO thumbnail_ytapi"))
    base._set_config('version', "13")
    base.session.commit()


def _migrate_v13_to_v14(base):
    """Add api_checked_at to source for YouTube Data API enrichment scheduling."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS api_checked_at TIMESTAMPTZ"))
    base._set_config('version', "14")
    base.session.commit()


def _migrate_v14_to_v15(base):
    """Replace api_checked_at with maint_checked JSONB for per-domain maintenance scheduling."""
    base.session.execute(text("ALTER TABLE source DROP COLUMN IF EXISTS api_checked_at"))
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS maint_checked JSONB"))
    base._set_config('version', "15")
    base.session.commit()


def _migrate_v15_to_v16(base):
    """Drop source.modified_date — redundant with max(video.published) in the channel view."""
    base.session.execute(text("ALTER TABLE source DROP COLUMN IF EXISTS modified_date"))
    base._set_config('version', "16")
    base.session.commit()


def _migrate_v16_to_v17(base):
    """Convert date-only fields from TIMESTAMPTZ to DATE."""
    stmts = [
        "ALTER TABLE video  ALTER COLUMN unavailable_date TYPE DATE USING unavailable_date::date",
        "ALTER TABLE video  ALTER COLUMN archive_date     TYPE DATE USING archive_date::date",
        "ALTER TABLE source ALTER COLUMN added_date       TYPE DATE USING added_date::date",
        "ALTER TABLE source ALTER COLUMN unavailable_date TYPE DATE USING unavailable_date::date",
        "ALTER TABLE source ALTER COLUMN published_at     TYPE DATE USING published_at::date",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "17")
    base.session.commit()


def _migrate_v17_to_v18(base):
    """Convert video.oembed_checked_at from TIMESTAMPTZ to DATE (90-day interval needs no time precision)."""
    base.session.execute(text(
        "ALTER TABLE video ALTER COLUMN oembed_checked_at TYPE DATE USING oembed_checked_at::date"
    ))
    base._set_config('version', "18")
    base.session.commit()


def _migrate_v20_to_v21(base):
    """Add added_date to video for DB-insertion-based filtering in video find."""
    base.session.execute(text("ALTER TABLE video ADD COLUMN IF NOT EXISTS added_date DATE"))
    base._set_config('version', "21")
    base.session.commit()


def _migrate_v22_to_v23(base):
    """Redesign ia_upload_log: FK to video, start/end times, dest, richer error fields.
    Drop and recreate — table was new in v22 with no production data."""
    stmts = [
        "DROP TABLE IF EXISTS ia_upload_log",
        """CREATE TABLE ia_upload_log (
            id               SERIAL PRIMARY KEY,
            video_id         INTEGER NOT NULL REFERENCES video(id) ON DELETE CASCADE,
            extractor_id     TEXT NOT NULL,
            started_at       TIMESTAMPTZ NOT NULL,
            ended_at         TIMESTAMPTZ NOT NULL,
            dest             TEXT NOT NULL,
            log_code         TEXT,
            hostname         TEXT,
            job              TEXT,
            "user"           TEXT,
            proxy            TEXT,
            log_full         TEXT,
            error_detail     JSONB,
            ia_status_code   VARCHAR(32),
            ia_task_id       TEXT,
            ia_item_existed  BOOLEAN,
            video_filesize   BIGINT,
            yt_filesize_actual BIGINT,
            yt_format        TEXT
        )""",
        "CREATE INDEX ix_ia_upload_log_video_id ON ia_upload_log (video_id)",
        "CREATE INDEX ix_ia_upload_log_code_ended ON ia_upload_log (log_code, ended_at)",
        'CREATE INDEX ix_ia_upload_log_user_ended ON ia_upload_log ("user", ended_at)',
        "ALTER TABLE ia_user ADD COLUMN IF NOT EXISTS last_slowdown_at TIMESTAMPTZ",
        "ALTER TABLE ia_user ADD COLUMN IF NOT EXISTS cooldown_until TIMESTAMPTZ",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "23")
    base.session.commit()


def _migrate_v25_to_v26(base):
    """Drop video live datetime fields; add source.check_live_last DATE."""
    stmts = [
        "ALTER TABLE video DROP COLUMN IF EXISTS check_live_last",
        "ALTER TABLE video DROP COLUMN IF EXISTS live_since",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS check_live_last DATE",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "26")
    base.session.commit()


def _migrate_v24_to_v25(base):
    """Drop source.sync_last — derivable as sync_next - delta."""
    base.session.execute(text("ALTER TABLE source DROP COLUMN IF EXISTS sync_last"))
    base._set_config('version', "25")
    base.session.commit()


def _migrate_v23_to_v24(base):
    """Schema cleanup: drop available flags; rename unavailable_* to deleted_* on video; drop source.unavailable_date."""
    stmts = [
        "DROP INDEX IF EXISTS ix_video_available",
        "ALTER TABLE video DROP COLUMN IF EXISTS available",
        "ALTER TABLE source DROP COLUMN IF EXISTS available",
        "ALTER TABLE video RENAME COLUMN unavailable_date TO deleted_date",
        "ALTER TABLE video RENAME COLUMN unavailable_reason TO deleted_reason",
        "ALTER TABLE source DROP COLUMN IF EXISTS unavailable_date",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS deleted_reason TEXT",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "24")
    base.session.commit()


def _migrate_v21_to_v22(base):
    """Add ia_user and ia_upload_log tables for archive upload tracking."""
    stmts = [
        """CREATE TABLE IF NOT EXISTS ia_user (
            id SERIAL PRIMARY KEY,
            "user" TEXT NOT NULL UNIQUE,
            name TEXT,
            s3_access TEXT,
            s3_secret TEXT,
            success INTEGER NOT NULL DEFAULT 0,
            failure INTEGER NOT NULL DEFAULT 0,
            disable BOOLEAN NOT NULL DEFAULT FALSE
        )""",
        """CREATE TABLE IF NOT EXISTS ia_upload_log (
            id SERIAL PRIMARY KEY,
            date TIMESTAMPTZ NOT NULL,
            extractor_id TEXT NOT NULL,
            log_code TEXT,
            hostname TEXT,
            ip_add TEXT,
            job TEXT,
            "user" TEXT,
            proxy TEXT,
            log_full TEXT,
            video_duration INTEGER,
            video_filesize BIGINT,
            ia_status_code VARCHAR(32)
        )""",
        'CREATE INDEX IF NOT EXISTS ix_ia_upload_log_code_date ON ia_upload_log (log_code, "date")',
        "CREATE INDEX IF NOT EXISTS ix_ia_upload_log_extractor_id ON ia_upload_log (extractor_id)",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "22")
    base.session.commit()


def _migrate_v19_to_v20(base):
    """Add deleted_date to source; create find_text table for keyword search."""
    stmts = [
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS deleted_date DATE",
        "CREATE TABLE IF NOT EXISTS find_text (term TEXT PRIMARY KEY)",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "20")
    base.session.commit()


def _migrate_v18_to_v19(base):
    """A/HC/LC rename pass: sync_last/sync_next on source; check_live_last + maint_*_last on video; drop maint_checked JSONB."""
    stmts = [
        "ALTER TABLE source RENAME COLUMN last_synced TO sync_last",
        "ALTER TABLE source RENAME COLUMN next_sync TO sync_next",
        "ALTER TABLE source DROP COLUMN IF EXISTS maint_checked",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS maint_yt_last DATE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS maint_ia_last DATE",
        "ALTER TABLE source ADD COLUMN IF NOT EXISTS maint_ac_last DATE",
        "ALTER INDEX IF EXISTS ix_source_next_allow RENAME TO ix_source_sync_next_allow",
        "ALTER TABLE video RENAME COLUMN live_checked_at TO check_live_last",
        "ALTER TABLE video RENAME COLUMN oembed_checked_at TO maint_yt_last",
        "ALTER TABLE video ADD COLUMN IF NOT EXISTS maint_ia_last DATE",
        "ALTER TABLE video ADD COLUMN IF NOT EXISTS maint_ac_last DATE",
        "ALTER TABLE video RENAME COLUMN live_status_since TO live_since",
    ]
    for stmt in stmts:
        base.session.execute(text(stmt))
    base._set_config('version', "19")
    base.session.commit()


def _migrate_v26_to_v27(base):
    """Add upload_attempt (live upload log); replace ytac's redesigned ia_upload_log with a
    frozen archive of altcen's table. Its rows are re-imported by import_from_altcen.py."""
    base.session.execute(text("DROP TABLE IF EXISTS ia_upload_log"))
    for stmt in UPLOAD_LOG_DDL:
        base.session.execute(text(stmt))
    base._set_config('version', "27")
    base.session.commit()


def _migrate_v27_to_v28(base):
    """playlist.user_id's foreign key gets ON DELETE CASCADE, as in altcen. The import dropped the
    rule, and without it deleting a user who owns a playlist fails (the ORM sets the NOT NULL
    user_id to NULL)."""
    found = base.session.execute(text("""
        SELECT c.conname FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
        WHERE c.contype = 'f' AND c.conrelid = 'playlist'::regclass AND a.attname = 'user_id'
    """)).scalars().all()
    for name in found:
        base.session.execute(text(f'ALTER TABLE playlist DROP CONSTRAINT "{name}"'))
    base.session.execute(text(
        "ALTER TABLE playlist ADD CONSTRAINT playlist_user_id_fkey "
        "FOREIGN KEY (user_id) REFERENCES altcen_user (id) ON DELETE CASCADE"
    ))
    base._set_config('version', "28")
    base.session.commit()


def _migrate_v28_to_v29(base):
    """Trigram indexes on video title, description and tags (db.VIDEO_TRGM_DDL), so term search uses
    an index instead of scanning every video. An index that already exists is skipped by a catalog
    check, not by IF NOT EXISTS: CREATE INDEX takes its share lock on video before it checks the name,
    so it would wait for open writers and block all writes to video behind it. A big database builds
    them beforehand with scripts/build_trgm_indexes.sql (CONCURRENTLY); this step then touches no lock."""
    base.session.execute(text("SET LOCAL maintenance_work_mem = '1GB'"))
    existing = set(base.session.execute(text(
        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND tablename = 'video'"
    )).scalars())
    for stmt in db.VIDEO_TRGM_DDL:
        name = re.search(r'INDEX IF NOT EXISTS (\w+)', stmt)
        if name and name.group(1) in existing:
            continue
        base.session.execute(text(stmt))
    base._set_config('version', "29")
    base.session.commit()


def _migrate_v29_to_v30(base):
    """source.hidden: a channel kept out of mv_channel. ADD COLUMN with a constant default rewrites
    nothing on PG 11+, so the step is instant. The views are rebuilt by `ytac init --create-views`."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS hidden BOOLEAN NOT NULL DEFAULT false"))
    base._set_config('version', "30")
    base.session.commit()


def _migrate_v30_to_v31(base):
    """source.emptied_date: a channel YouTube still has, with no public videos. A nullable column
    without a default: instant."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS emptied_date DATE"))
    base._set_config('version', "31")
    base.session.commit()


def _migrate_v31_to_v32(base):
    """source.alive_last: when a removed channel was last known to exist. A nullable column without
    a default: instant."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS alive_last DATE"))
    base._set_config('version', "32")
    base.session.commit()


def _migrate_v32_to_v33(base):
    """source.wayback_next: when 'wayback sync' is next due. A nullable column without a default:
    instant."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS wayback_next TIMESTAMP WITH TIME ZONE"))
    base._set_config('version', "33")
    base.session.commit()


def _migrate_v33_to_v34(base):
    """find_text: one term per word whatever its case. Of each set the lowercase one stays (it sorts
    last in the C collation)."""
    base.session.execute(text("""DELETE FROM find_text a USING find_text b
        WHERE lower(a.term) = lower(b.term) AND a.term COLLATE "C" < b.term COLLATE "C" """))
    base.session.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_find_text_lower ON find_text (lower(term))"))
    base._set_config('version', "34")
    base.session.commit()


def _migrate_v34_to_v35(base):
    """find_text.twitter: the terms also searched on X."""
    base.session.execute(text(
        "ALTER TABLE find_text ADD COLUMN IF NOT EXISTS twitter BOOLEAN NOT NULL DEFAULT false"))
    base._set_config('version', "35")
    base.session.commit()


def _migrate_v35_to_v36(base):
    """filmot_channel and filmot_video: what Filmot answered (ytac.filmot). New, empty tables."""
    conn = base.session.connection()
    db.FilmotChannel.__table__.create(conn, checkfirst=True)
    db.FilmotVideo.__table__.create(conn, checkfirst=True)
    base._set_config('version', "36")
    base.session.commit()


def _migrate_v36_to_v37(base):
    """filmot_channel.data and filmot_video.data: the whole record Filmot sent. Nullable: instant."""
    for table in ('filmot_channel', 'filmot_video'):
        base.session.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS data JSONB"))
    base._set_config('version', "37")
    base.session.commit()


def _migrate_v37_to_v38(base):
    """source.ac_mirrored: the channel's IA copies are on AC. A constant default rewrites nothing: instant."""
    base.session.execute(text("ALTER TABLE source ADD COLUMN IF NOT EXISTS ac_mirrored BOOLEAN NOT NULL DEFAULT false"))
    base._set_config('version', "38")
    base.session.commit()


def _migrate_v38_to_v39(base):
    """upload_attempt.uploaded_bytes. Nullable: instant, but it needs an exclusive lock that the
    uploaders' transactions can hold up, so give up after 5 s rather than queue them all."""
    base.session.execute(text("SET LOCAL lock_timeout = '5s'"))
    base.session.execute(text("ALTER TABLE upload_attempt ADD COLUMN IF NOT EXISTS uploaded_bytes BIGINT"))
    base._set_config('version', "39")
    base.session.commit()
