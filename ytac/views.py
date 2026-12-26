import re

from sqlalchemy import text


_MV_PLAYLIST = """
CREATE MATERIALIZED VIEW mv_playlist AS
SELECT id,
    hashid,
    title,
    description,
    user_id,
    videos,
    video_count,
    view_counter,
    created,
    updated,
    public,
    featured_video,
    featured_video_id
FROM playlist
ORDER BY id DESC
"""

_IX_MV_PLAYLIST = [
    "CREATE UNIQUE INDEX ix_mv_playlist_id ON mv_playlist (id)",
]

_MV_ALTCEN_USER = """
CREATE MATERIALIZED VIEW mv_altcen_user AS
SELECT id,
    username,
    description,
    view_counter,
    featured_playlist,
    public
FROM altcen_user
ORDER BY id DESC
"""

_IX_MV_ALTCEN_USER = [
    "CREATE UNIQUE INDEX ix_mv_altcen_user_id ON mv_altcen_user (id)",
]

_MV_CATEGORY = """
CREATE MATERIALIZED VIEW mv_category AS
SELECT c.id,
    c.name,
    c.icon,
    count(v.category) AS video_count
FROM video v
JOIN category c ON c.name = v.category
WHERE (v.ac_exists OR v.ia_exists) AND v.allow AND (v.deleted OR v.limited)
GROUP BY c.id, c.name, c.icon
ORDER BY count(v.category) DESC
"""

_IX_MV_CATEGORY = (
    "CREATE UNIQUE INDEX ix_mv_category_id ON mv_category (id)"
)

# Only channel sources (UC…) reach the site for now (user, 2026-11-01): playlist sources (PL…) are synced
# and linked but kept out of mv_video and mv_channel until their pages are designed (the censored count and
# the list of a source must come from the same membership). The channel shown for a video (source_title,
# source_extractor_data) is ONE channel, both columns from the same row; min() over all sources let 'PL…'
# win ('P' < 'U') and picked title and id independently. A video with no channel source is not listed.
# To bring playlists back, drop the `LIKE 'UC%'` filters here and in mv_channel.
_MV_VIDEO = """
CREATE MATERIALIZED VIEW mv_video AS
SELECT v.id,
    v.archive_date,
    v.extractor_data,
    v.allow,
    v.deleted,
    v.limited,
    v.published,
    v.title,
    v.thumbnail_ytdlp,
    v.thumbnail_ac,
    v.view_count,
    v.duration,
    v.description,
    v.category,
    v.tags,
    v.ia_exists,
    v.ia_restricted,
    v.ac_exists,
    v.view_count_ac,
    v.videofile,
    v.ia_dark,
    v.ia_loggedin,
    v.ia_novideo,
    v.deleted_date,
    src.title               AS source_title,
    src.extractor_data      AS source_extractor_data
FROM video v
CROSS JOIN LATERAL (
    SELECT s.title, s.extractor_data
    FROM content ct
    JOIN source s ON s.id = ct.source_id
    WHERE ct.video_id = v.id AND s.extractor_data LIKE 'UC%'
    ORDER BY s.extractor_data
    LIMIT 1
) src
WHERE (v.deleted OR v.limited)
    AND (v.ac_exists OR (v.ia_exists AND NOT v.ia_novideo))
    AND v.allow
ORDER BY v.id DESC
"""

_IX_MV_VIDEO = [
    "CREATE UNIQUE INDEX ix_mv_video_id ON mv_video (id)",
    "CREATE INDEX ix_mv_video_extractor_data ON mv_video (extractor_data)",
]

_MV_CHANNEL = """
CREATE MATERIALIZED VIEW mv_channel AS
SELECT s.id,
    s.extractor_data,
    s.url,
    s.title,
    s.published_at,
    s.thumbnail_ytdlp,
    s.thumbnail_ytapi,
    s.view_count,
    s.channel_follower_count,
    s.description,
    s.uploader_id,
    s.deleted,
    s.deleted_date,
    s.deleted_reason,
    s.archive_full,
    s.added_date,
    s.archive_part,
    s.archive_latest,
    s.delta,
    s.archive_full_was,
    s.archive_part_was,
    s.video_count,
    s.allow,
    max(v.published)         AS newest_video,
    count(v.id)              AS total,
    count(v.id) FILTER (
        WHERE (v.deleted OR v.limited) AND (v.ia_exists OR v.ac_exists) AND v.allow
    ) AS limited,
    count(v.id) FILTER (
        WHERE (v.ia_exists OR v.ac_exists) AND v.allow
    ) AS archived
FROM video v
JOIN content ct ON ct.video_id = v.id
JOIN source s ON s.id = ct.source_id
WHERE s.extractor_data LIKE 'UC%' AND NOT s.hidden
GROUP BY s.id
HAVING count(v.id) > 0
ORDER BY s.id DESC
"""

_IX_MV_CHANNEL = [
    "CREATE UNIQUE INDEX ix_mv_channel_id ON mv_channel (id)",
]

# Title and channel-name vocabulary for altcensored's spelling correction ("holocost" -> "holocaust",
# "mesrey" -> "mersey"): each lowercase, unstemmed word of the mv_video titles and channel names
# (source_title) and how many videos have it in either. ts_stat runs its query string at
# build time, and since PG 17 CREATE/REFRESH MATERIALIZED VIEW run with search_path = pg_catalog,
# pg_temp, so mv_video must stay schema-qualified there. It reads the live mv_video by name: it is
# refreshed after it (last in _VIEWS) and create_all builds it after the other views are swapped in
# (_AFTER_SWAP). Measured on production 2026-11-25: 262,286 words, 30 MB with indexes, 7.2 s.
# _SEARCH_WORDS_EXCLUDE: lowercase words the user keeps out of the corrections.
_SEARCH_WORDS_EXCLUDE = ('spotnik',)
_MV_SEARCH_WORDS = f"""
CREATE MATERIALIZED VIEW mv_search_words AS
SELECT word, ndoc
FROM ts_stat($$SELECT to_tsvector('simple', COALESCE(title, '') || ' ' || COALESCE(source_title, ''))
              FROM public.mv_video$$)
WHERE length(word) BETWEEN 3 AND 30
  AND word !~ '^[0-9]+$'
  AND word NOT IN ({', '.join(f"'{w}'" for w in _SEARCH_WORDS_EXCLUDE)})
"""

_IX_MV_SEARCH_WORDS = [
    "CREATE UNIQUE INDEX ix_mv_search_words_word ON mv_search_words (word)",
    "CREATE INDEX ix_mv_search_words_trgm ON mv_search_words USING gin (word gin_trgm_ops)",
]

_VIEWS = [
    ('mv_playlist',     _MV_PLAYLIST,     _IX_MV_PLAYLIST),
    ('mv_altcen_user',  _MV_ALTCEN_USER,  _IX_MV_ALTCEN_USER),
    ('mv_category',     _MV_CATEGORY,     _IX_MV_CATEGORY),
    ('mv_video',        _MV_VIDEO,        _IX_MV_VIDEO),
    ('mv_channel',      _MV_CHANNEL,      _IX_MV_CHANNEL),
    ('mv_search_words', _MV_SEARCH_WORDS, _IX_MV_SEARCH_WORDS),
]

# views that read another matview by name (not through a dependency Postgres tracks), so create_all
# builds them only once the views they read are the new ones under their final names
_AFTER_SWAP = {'mv_search_words'}

_NAMES = [name for name, _, _ in _VIEWS]

# BM25 (ParadeDB pg_search) indexes for altcensored's search (it switched on 2026-11-25; the tsvector
# `document` columns and their GIN indexes were dropped after that). Created only where the pg_search
# extension is installed (has_pg_search): a superuser installs it, and a DB without it (tests, other nodes) gets none.
# Free text: Unicode words, ASCII folding (cancion finds canción), English stemming as the old tsvector
# columns' default config. IDs are literal (exact, case-sensitive). Tags are the expression
# tags::text, queried as `tags::pdb.alias('tags')` or `(tags::text)`: no extra matview column.
# Tested on a production-size copy, 2026-11-25 (.claude/plans/pg-search-bm25-results-for-altcensored.md
# in ytac-suite); production gets them with scripts/build_bm25_indexes.sql, without a view rebuild.
_WORDS = "pdb.unicode_words('ascii_folding=true', 'stemmer=english')"
_BM25 = {
    'mv_video': f"""CREATE INDEX ix_mv_video_bm25 ON mv_video USING paradedb (
        id,
        (title::{_WORDS}),
        (description::{_WORDS}),
        (source_title::{_WORDS}),
        (category::{_WORDS}),
        ((tags::text)::pdb.unicode_words('alias=tags', 'ascii_folding=true', 'stemmer=english')),
        (extractor_data::pdb.literal),
        (source_extractor_data::pdb.literal),
        published,
        view_count
    )""",
    'mv_channel': f"""CREATE INDEX ix_mv_channel_bm25 ON mv_channel USING paradedb (
        id,
        (title::{_WORDS}),
        (description::{_WORDS}),
        (uploader_id::{_WORDS}),
        (extractor_data::pdb.literal)
    )""",
    'mv_playlist': f"""CREATE INDEX ix_mv_playlist_bm25 ON mv_playlist USING paradedb (
        id,
        (title::{_WORDS}),
        (description::{_WORDS}),
        (hashid::pdb.literal),
        public
    )""",
    'mv_altcen_user': f"""CREATE INDEX ix_mv_altcen_user_bm25 ON mv_altcen_user USING paradedb (
        id,
        (username::{_WORDS}),
        (description::{_WORDS}),
        public
    )""",
}


def has_pg_search(session):
    """Whether the pg_search extension is installed in this database."""
    return bool(session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'pg_search'")).scalar())


# create_all builds every view under a temporary name and swaps them in at the end, so the live views
# stay readable while the new ones build (minutes for mv_video) and are replaced in one transaction.
_NEXT = '__next'
_INDEX = re.compile(r'(CREATE (?:UNIQUE )?INDEX )(\w+)( ON )(\w+)')


def _kind(session, name):
    return session.execute(text(
        "SELECT relkind FROM pg_class WHERE relname = :name AND relnamespace = 'public'::regnamespace"
    ), {'name': name}).scalar()


def _drop(session, name):
    # IF EXISTS doesn't skip an object of the other kind, so drop by what is there
    kind = _kind(session, name)
    if kind == 'm':
        session.execute(text(f'DROP MATERIALIZED VIEW {name} CASCADE'))
    elif kind is not None:
        session.execute(text(f'DROP TABLE {name} CASCADE'))


def _index_statements(name, ix_sql, bm25):
    stmts = list(ix_sql) if isinstance(ix_sql, list) else [ix_sql]
    if bm25 and name in _BM25:
        stmts.append(_BM25[name])
    return stmts


def _build(session, name, mv_sql, ix_sql, bm25):
    """Build one view as <name>__next with its indexes as <index>__next; returns the index names."""
    tmp = name + _NEXT
    _drop(session, tmp)                         # left by a run that failed before its commit
    session.execute(text(mv_sql.replace(f'CREATE MATERIALIZED VIEW {name} AS',
                                        f'CREATE MATERIALIZED VIEW {tmp} AS', 1)))
    indexes = []
    for stmt in _index_statements(name, ix_sql, bm25):
        m = _INDEX.search(stmt)
        assert m and m.group(4) == name, stmt
        session.execute(text(_INDEX.sub(lambda m: f'{m.group(1)}{m.group(2)}{_NEXT}{m.group(3)}{tmp}', stmt, 1)))
        indexes.append(m.group(2))
    return indexes


def _swap(session, name, indexes):
    _drop(session, name)
    session.execute(text(f'ALTER MATERIALIZED VIEW {name}{_NEXT} RENAME TO {name}'))
    for ix in indexes:
        session.execute(text(f'ALTER INDEX {ix}{_NEXT} RENAME TO {ix}'))


def create_all(session):
    """Create the views and their indexes, or rebuild them without taking the live ones away: each
    view is built as <name>__next with indexes <index>__next, then, in the same transaction, the old
    view is dropped and the new one and its indexes renamed. Readers only wait for that final swap.
    Views in _AFTER_SWAP get a second build-and-swap round, reading the new views."""
    # building mv_video over millions of rows outlasts a per-role statement_timeout (altcen: 30 s)
    session.execute(text('SET LOCAL statement_timeout = 0'))
    bm25 = has_pg_search(session)
    for round_ in ([v for v in _VIEWS if v[0] not in _AFTER_SWAP], [v for v in _VIEWS if v[0] in _AFTER_SWAP]):
        built = [(name, _build(session, name, mv_sql, ix_sql, bm25)) for name, mv_sql, ix_sql in round_]
        for name, indexes in built:
            _swap(session, name, indexes)
    session.commit()


def refresh_all(session):
    session.execute(text('SET LOCAL statement_timeout = 0'))
    existing = set(session.execute(text(
        "SELECT matviewname FROM pg_matviews WHERE schemaname = 'public'"
    )).scalars())
    for name in _NAMES:
        if name in existing:
            session.execute(text(f'REFRESH MATERIALIZED VIEW CONCURRENTLY {name}'))
    session.commit()
