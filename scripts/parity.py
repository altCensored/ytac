#!/usr/bin/env python3
"""Check that a ytac DB holds what import_from_altcen.py should have copied from altcen.

Standalone: needs only psycopg (3) or psycopg2, no ytac install. Both databases are read in one
REPEATABLE READ, read-only transaction each, so it can't write even with a read-write role, and
it never prints a URL or (for users, e-mail addresses, IA keys) a value; mismatches in those
tables show only ids.

    OLD_DATABASE_URL=postgresql://…/altcen NEW_DATABASE_URL=postgresql://…/ytac scripts/parity.py

    --subset     the new DB came from `import_from_altcen.py --limit=N`: compare only the sources it
                 holds, and the videos linked to them
    --skip-ia    the import used --skip-ia-tables: check that the new DB holds no IA keys instead
    --sample N   videos compared row by row (default 5000; sources and small tables are always
                 compared in full)
    --full       also compare every video, by hashes of 100000-id buckets; slow (minutes)
    --seed S     sample seed (default 1), so a run can be repeated
    --no-views   skip the mv_* checks (always skipped with --subset: altcen's views cover everything)
    --ids A,B    compare only these videos, row by row (to look into a --full mismatch)

It also compares the delete rule of every foreign key ytac has with altcen's (a constraint can be lost
while the data matches).

Exit status 1 if any check FAILs. WARN is for things that can differ without a bad import (the
old materialized views are as stale as their last refresh).

What the import does on purpose, and so what is not a failure:
- A video stored twice in altcen (same YouTube ID) becomes one row: the newest, with merged IA/AC
  fields. Those videos are left out of the video comparisons and reported as INFO.
- yt-syncac's year-1 'sync now' `next` becomes sync_next NULL; dates before 2000 become NULL.
- Sources that were already deleted get maint_ia_last = maint_ac_last = the import date.
Run it before ytac syncs anything; a sync changes videos and sources, which then differ.
"""
import argparse
import os
import re
import sys
import time

try:
    import psycopg
except ImportError:
    import psycopg2 as psycopg


PASS, FAIL, WARN, INFO, SKIP = 'PASS', 'FAIL', 'WARN', 'INFO', 'SKIP'
BUCKET = 100000
CHUNK = 500
NULL_MARK = '~null~'
NULL_SQL = f"'{NULL_MARK}'"

# one line per column: (label, SQL on the altcen side, SQL on the ytac side). Every expression is
# cast to text, so the two sides compare as strings whatever their column types.
DATE = "CASE WHEN {c} < '2000-01-01' THEN NULL ELSE {c}::date END"
SOURCE_COLS = [
    ('id', 'e.id', 'id'),
    ('extractor_data', 's.ytc_id', 'extractor_data'),
    ('url', "'https://www.youtube.com/channel/' || s.ytc_id", 'url'),
    ('allow', 'e.allow', 'allow'),
    ('sync_next',
     "CASE WHEN s.next < '2000-01-01' THEN NULL ELSE floor(extract(epoch FROM s.next)) END",
     'floor(extract(epoch FROM sync_next))'),
    ('delta', 's.delta', 'delta'),
    ('title', 's.ytc_title', 'title'),
    ('description', 's.ytc_description', 'description'),
    ('thumbnail_ytdlp', 's.ytc_thumbnail', 'thumbnail_ytdlp'),
    ('thumbnail_ytapi', 's.ytc_thumbnailurl', 'thumbnail_ytapi'),
    ('added_date', DATE.format(c='s.ytc_addeddate'), 'added_date'),
    ('uploader_id', 's.ytc_customurl', 'uploader_id'),
    ('channel_follower_count', 's.ytc_subscribercount', 'channel_follower_count'),
    ('published_at', 's.ytc_publishedat', 'published_at'),
    ('view_count', 's.ytc_viewcount', 'view_count'),
    ('video_count', 's.ytc_videocount', 'video_count'),
    ('deleted', 'COALESCE(s.ytc_deleted, false)', 'deleted'),
    ('archive_full', 'COALESCE(s.ytc_archive, false)', 'archive_full'),
    ('archive_part', 'COALESCE(s.ytc_partarchive, false)', 'archive_part'),
    ('archive_latest', 'COALESCE(s.ytc_latestarchive, false)', 'archive_latest'),
    ('archive_full_was', 'COALESCE(s.was_full, false)', 'archive_full_was'),
    ('archive_part_was', 'COALESCE(s.was_part, false)', 'archive_part_was'),
    ('deleted_date', DATE.format(c='s.ytc_deleteddate'), 'deleted_date'),
]
# tags: altcen keeps 'a, b' text, ytac a jsonb list of the trimmed, non-empty parts. The import trims
# with Python's str.strip(), which also removes U+00A0 and the other Unicode spaces.
SPACE = r'[\s\u00a0\u0085\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\x1c-\x1f]'
OLD_TAGS = (
    "NULLIF(to_jsonb(ARRAY(SELECT t FROM (SELECT regexp_replace(v, '^" + SPACE + "+|" + SPACE + "+$', '', 'g') AS t, ord "
    "FROM unnest(string_to_array(tags, ',')) WITH ORDINALITY AS u(v, ord)) x WHERE t <> '' ORDER BY ord)), '[]'::jsonb)"
)
VIDEO_COLS = [
    ('id', 'id', 'id'),
    ('extractor_data', 'extractor_data', 'extractor_data'),
    ('allow', 'allow', 'allow'),
    ('title', 'title', 'title'),
    ('description', 'description', 'description'),
    ('thumbnail_ytdlp', 'thumbnail', 'thumbnail_ytdlp'),
    ('thumbnail_ac', 'thumbnail_ac', 'thumbnail_ac'),
    ('tags', OLD_TAGS, 'tags'),
    ('category', 'category', 'category'),
    ('view_count', 'yt_views', 'view_count'),
    ('published', DATE.format(c='published'), 'published'),
    ('duration', 'duration', 'duration'),
    ('view_count_ac', 'ac_views', 'view_count_ac'),
    ('filesize_approx', 'filesize_approx', 'filesize_approx'),
    ('deleted_date', DATE.format(c='yt_deleted_date'), 'deleted_date'),
    ('deleted_reason', 'yt_error_message', 'deleted_reason'),
    ('live_status', 'live_status', 'live_status'),
    ('videofile', 'videofile', 'videofile'),
    ('added_date', DATE.format(c='addeddate'), 'added_date'),
    ('maint_yt_last', DATE.format(c='prev'), 'maint_yt_last'),
    ('limited', 'COALESCE(yt_limited, false)', 'limited'),
    ('deleted', 'COALESCE(yt_deleted, false)', 'deleted'),
    ('ac_exists', 'COALESCE(exists_ac, false)', 'ac_exists'),
    ('ac_exists_mkv', 'COALESCE(exists_ac_mkv, false)', 'ac_exists_mkv'),
    ('ia_exists', 'COALESCE(exists_ia, false)', 'ia_exists'),
    ('ia_novideo', 'COALESCE(novideo_ia, false)', 'ia_novideo'),
    ('ia_restricted', 'COALESCE(restricted_ia, false)', 'ia_restricted'),
    ('ia_loggedin', 'COALESCE(loggedin_ia, false)', 'ia_loggedin'),
    ('ia_uploadother', 'COALESCE(uploaderother_ia, false)', 'ia_uploadother'),
    ('ia_dark', 'COALESCE(dark_ia, false)', 'ia_dark'),
    ('found', 'COALESCE(found, false)', 'found'),
]

# summary numbers, compared between the two sides: (label, altcen SQL, ytac SQL)
SOURCE_AGGS = [
    ('deleted', 'count(*) FILTER (WHERE COALESCE(s.ytc_deleted, false))', 'count(*) FILTER (WHERE deleted)'),
    ('allow', 'count(*) FILTER (WHERE e.allow)', 'count(*) FILTER (WHERE allow)'),
    ('archive_full', 'count(*) FILTER (WHERE s.ytc_archive)', 'count(*) FILTER (WHERE archive_full)'),
    ('archive_part', 'count(*) FILTER (WHERE s.ytc_partarchive)', 'count(*) FILTER (WHERE archive_part)'),
    ('archive_latest', 'count(*) FILTER (WHERE s.ytc_latestarchive)', 'count(*) FILTER (WHERE archive_latest)'),
    ('sync_next NULL (due now)', "count(*) FILTER (WHERE s.next IS NULL OR s.next < '2000-01-01')",
     'count(*) FILTER (WHERE sync_next IS NULL)'),
    ('sum delta (seconds)', 'COALESCE(extract(epoch FROM sum(s.delta)), 0)', 'COALESCE(extract(epoch FROM sum(delta)), 0)'),
    ('sum follower count', 'COALESCE(sum(s.ytc_subscribercount), 0)', 'COALESCE(sum(channel_follower_count), 0)'),
]
VIDEO_AGGS = [
    ('deleted', 'count(*) FILTER (WHERE yt_deleted)', 'count(*) FILTER (WHERE deleted)'),
    ('limited', 'count(*) FILTER (WHERE yt_limited)', 'count(*) FILTER (WHERE limited)'),
    ('allow', 'count(*) FILTER (WHERE allow)', 'count(*) FILTER (WHERE allow)'),
    ('on IA', 'count(*) FILTER (WHERE exists_ia)', 'count(*) FILTER (WHERE ia_exists)'),
    ('on AC', 'count(*) FILTER (WHERE exists_ac)', 'count(*) FILTER (WHERE ac_exists)'),
    ('on AC as mkv', 'count(*) FILTER (WHERE exists_ac_mkv)', 'count(*) FILTER (WHERE ac_exists_mkv)'),
    ('ia_novideo', 'count(*) FILTER (WHERE novideo_ia)', 'count(*) FILTER (WHERE ia_novideo)'),
    ('ia_restricted', 'count(*) FILTER (WHERE restricted_ia)', 'count(*) FILTER (WHERE ia_restricted)'),
    ('found', 'count(*) FILTER (WHERE found)', 'count(*) FILTER (WHERE found)'),
    ('no description', 'count(*) FILTER (WHERE description IS NULL)', 'count(*) FILTER (WHERE description IS NULL)'),
    ('with deleted_date', "count(*) FILTER (WHERE yt_deleted_date >= '2000-01-01')",
     'count(*) FILTER (WHERE deleted_date IS NOT NULL)'),
    ('with published', "count(*) FILTER (WHERE published >= '2000-01-01')",
     'count(*) FILTER (WHERE published IS NOT NULL)'),
    ('with maint_yt_last', "count(*) FILTER (WHERE prev >= '2000-01-01')",
     'count(*) FILTER (WHERE maint_yt_last IS NOT NULL)'),
    ('sum duration', 'COALESCE(sum(duration), 0)', 'COALESCE(sum(duration), 0)'),
    ('sum views', 'COALESCE(sum(yt_views), 0)', 'COALESCE(sum(view_count), 0)'),
    ('sum AC views', 'COALESCE(sum(ac_views), 0)', 'COALESCE(sum(view_count_ac), 0)'),
    ('sum filesize', 'COALESCE(sum(filesize_approx), 0)', 'COALESCE(sum(filesize_approx), 0)'),
    # text lengths: cheap, and they catch a changed title or description in a row the sample misses
    ('sum title length', 'COALESCE(sum(length(title)), 0)', 'COALESCE(sum(length(title)), 0)'),
    ('sum description length', 'COALESCE(sum(length(description)), 0)', 'COALESCE(sum(length(description)), 0)'),
    ('sum thumbnail length', 'COALESCE(sum(length(thumbnail)), 0)', 'COALESCE(sum(length(thumbnail_ytdlp)), 0)'),
    ('sum deleted_reason length', 'COALESCE(sum(length(yt_error_message)), 0)', 'COALESCE(sum(length(deleted_reason)), 0)'),
]

# small tables, compared as whole sets: (table, altcen SELECT, ytac SELECT, sensitive); the first
# column is the key. Sensitive tables show ids only.
WEBAPP = [
    ('category', 'SELECT cat_id, cat_name, TRIM(cat_image) FROM category',
     'SELECT id, name, icon FROM category', False),
    ('language', 'SELECT lang_id, lang_name, lang_code, lang_image, lang_image_css, lang_tagstring FROM language',
     'SELECT id, name, code, flag, flag_icon, tag_filter FROM language', False),
    ('translation', 'SELECT varname, en, de, es, fr, pt, nl, it, se FROM translation',
     'SELECT varname, en, de, es, fr, pt, nl, it, se FROM translation', False),
    ('counter', 'SELECT hash FROM counter', 'SELECT hash FROM counter', True),
    ('crypto', 'SELECT id, name, tag, address FROM crypto', 'SELECT id, name, tag, address FROM crypto', False),
    ('find_text', 'SELECT term FROM find_text', 'SELECT term FROM find_text', False),
    ('email_list',
     'SELECT id, email, username, email_source, email_subscribed, email_action, created_date, '
     'email_lastsent_date, updated FROM email_list',
     'SELECT id, email, username, source, subscribed, action, created, last_sent, updated FROM email_list', True),
    ('altcen_user',
     'SELECT id, email, email_verified, email_subscribed, email_action, password, watched, watchlater, '
     'created_date, email_verified_date, email_lastsent_date, updated, navtabs, navtabs_index, username, '
     'description, public, view_counter, contributor, NULLIF(settings::jsonb, \'null\'::jsonb), '
     'NULLIF(featured_playlist::jsonb, \'null\'::jsonb) FROM altcen_user',
     'SELECT id, email, email_verified, email_subscribed, email_action, password, watched, watchlater, '
     'created_date, email_verified_date, email_lastsent_date, updated, navtabs, navtabs_index, username, '
     'description, public, view_counter, contributor, settings, featured_playlist FROM altcen_user', True),
    ('playlist',
     'SELECT id, hashid, title, description, videos, video_count, created, updated, public, view_counter, '
     'user_id, NULLIF(featured_video::jsonb, \'null\'::jsonb), featured_video_id FROM playlist',
     'SELECT id, hashid, title, description, videos, video_count, created, updated, public, view_counter, '
     'user_id, featured_video, featured_video_id FROM playlist', False),
]
SEQUENCES = ['source', 'video', 'altcen_user', 'playlist', 'email_list', 'crypto', 'language',
             'ia_user', 'ia_upload_log', 'upload_attempt']
VIEWS = ['mv_video', 'mv_channel', 'mv_category', 'mv_playlist', 'mv_altcen_user']


class Report:
    def __init__(self):
        self.counts = {}

    def add(self, status, name, detail=''):
        print(f'[{status}] {name:<40} {detail}'.rstrip(), flush=True)
        self.counts[status] = self.counts.get(status, 0) + 1

    def same(self, name, old, new, expected=None, level=FAIL):
        """PASS if the new value equals the old one (or `expected`, when the import changes it)."""
        want = old if expected is None else expected
        if new == want:
            self.add(PASS, name, f'{new}')
        elif expected is None:
            self.add(level, name, f'old {old}, new {new}')
        else:
            self.add(level, name, f'old {old}, expected {want}, new {new}')


def connect(url):
    conn = psycopg.connect(url, options='-c statement_timeout=0 -c timezone=UTC -c default_transaction_read_only=on')
    with conn.cursor() as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
    return conn


def describe(conn):
    return f'{conn.info.host}/{conn.info.dbname}'


def rows(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params or None)
        return cur.fetchall()


def scalar(conn, sql, params=None):
    return rows(conn, sql, params)[0][0]


def exists(conn, relation):
    return scalar(conn, 'SELECT to_regclass(%(r)s) IS NOT NULL', {'r': relation})


def text_cols(cols, side):
    return ', '.join(f'({c[side]})::text' for c in cols)


def short(value, width=60):
    text = repr(value)
    return text if len(text) <= width else f'{text[:width - 3]}...'


class Scope:
    """The WHERE clauses that pick the rows to compare, the same on both sides."""

    def __init__(self, old, new, subset):
        self.subset = subset
        self.params = {'S': [r[0] for r in rows(new, 'SELECT id FROM source')] if subset else [], 'D': []}
        self.link = 'AND id IN (SELECT video_id FROM content WHERE source_id = ANY(%(S)s::int[]))' if subset else ''
        # videos stored twice under one YouTube ID: merged on import, so not comparable row by row
        self.params['D'] = [r[0] for r in rows(old, """
            SELECT extractor_data FROM entity WHERE type = 'video'
            GROUP BY extractor_data HAVING count(*) > 1
        """)]

    @property
    def old_sources(self):
        return 's.ytc_id IS NOT NULL' + (' AND e.id = ANY(%(S)s::int[])' if self.subset else '')

    @property
    def old_videos(self):
        return f"type = 'video' {self.link}"

    @property
    def old_videos_no_dups(self):
        return f"{self.old_videos} AND extractor_data <> ALL(%(D)s::text[])"

    new_videos_no_dups = 'extractor_data <> ALL(%(D)s::text[])'


OLD_SOURCE_FROM = 'source s JOIN entity e ON e.id = s.id'


def compare_aggs(rep, title, old, new, old_from, old_where, new_from, new_where, aggs, params):
    old_row = rows(old, f"SELECT {', '.join(a[1] for a in aggs)} FROM {old_from} WHERE {old_where}", params)[0]
    new_row = rows(new, f"SELECT {', '.join(a[2] for a in aggs)} FROM {new_from} WHERE {new_where}", params)[0]
    for (label, _, _), o, n in zip(aggs, old_row, new_row):
        rep.same(f'{title}: {label}', int(o), int(n))


def compare_rows(rep, name, old, new, cols, old_from, old_where, new_from, new_where, params, windows,
                 sensitive=False):
    """Compare every column of the rows in each window: (extra old SQL, extra new SQL, params)."""
    bad = []
    only_old = []
    only_new = []
    checked = 0
    for w_old, w_new, w_params in windows:
        p = {**params, **w_params}
        o = {r[0]: r for r in rows(old, f'SELECT {text_cols(cols, 1)} FROM {old_from} WHERE {old_where} {w_old}', p)}
        n = {r[0]: r for r in rows(new, f'SELECT {text_cols(cols, 2)} FROM {new_from} WHERE {new_where} {w_new}', p)}
        only_old += sorted(set(o) - set(n))
        only_new += sorted(set(n) - set(o))
        for key in set(o) & set(n):
            checked += 1
            diff = [i for i, (a, b) in enumerate(zip(o[key], n[key])) if a != b]
            if diff:
                bad.append((key, [(cols[i][0], o[key][i], n[key][i]) for i in diff]))
    if not (bad or only_old or only_new):
        rep.add(PASS, f'{name}: {checked} rows identical')
        return
    rep.add(FAIL, f'{name}: {len(bad)} differ, {len(only_old)} missing, {len(only_new)} extra',
            f'(of {checked} compared)')
    if only_old:
        print(f'         missing in ytac (ids): {only_old[:10]}')
    if only_new:
        print(f'         extra in ytac (ids): {only_new[:10]}')
    for key, diffs in sorted(bad, key=lambda b: int(b[0]) if b[0].isdigit() else 0)[:10]:
        if sensitive:
            print(f'         id {key}: columns {[d[0] for d in diffs]}')
        else:
            print(f'         id {key}: ' + '; '.join(f'{c}: old {short(a)} new {short(b)}' for c, a, b in diffs[:4]))


def windows_for_ids(ids, old_id, new_id):
    for i in range(0, len(ids), CHUNK):
        yield (f'AND {old_id} = ANY(%(ids)s::int[])', f'AND {new_id} = ANY(%(ids)s::int[])', {'ids': ids[i:i + CHUNK]})


def check_sources(rep, old, new, scope):
    print('\n== sources')
    p = scope.params
    rep.same('sources: count',
             scalar(old, f'SELECT count(*) FROM {OLD_SOURCE_FROM} WHERE {scope.old_sources}', p),
             scalar(new, 'SELECT count(*) FROM source'))
    skipped = scalar(old, 'SELECT count(*) FROM source WHERE ytc_id IS NULL')
    rep.add(INFO, 'sources without a channel id', f'{skipped} in altcen, not imported by design')
    compare_aggs(rep, 'sources', old, new, OLD_SOURCE_FROM, scope.old_sources, 'source', 'true', SOURCE_AGGS, p)
    n_deleted = scalar(new, 'SELECT count(*) FROM source WHERE deleted AND (maint_ia_last IS NULL OR maint_ac_last IS NULL)')
    if n_deleted:
        rep.add(WARN, 'deleted sources: maint dates', f'{n_deleted} lack maint_ia_last/maint_ac_last (import sets both)')
    else:
        rep.add(PASS, 'deleted sources: maint dates', 'all set')
    ids = [r[0] for r in rows(new, 'SELECT id FROM source ORDER BY id')]
    compare_rows(rep, 'sources: row by row', old, new, SOURCE_COLS, OLD_SOURCE_FROM, scope.old_sources,
                 'source', 'true', p, windows_for_ids(ids, 'e.id', 'id'))


def check_videos(rep, old, new, scope, sample, seed, full):
    print('\n== videos and links')
    p = scope.params
    groups = len(scope.params['D'])
    total_rows = scalar(old, f'SELECT count(*) FROM entity WHERE {scope.old_videos}', p)
    distinct = scalar(old, f'SELECT count(DISTINCT extractor_data) FROM entity WHERE {scope.old_videos}', p)
    rep.same('videos: count', total_rows, scalar(new, 'SELECT count(*) FROM video'), expected=distinct)
    rep.add(INFO, 'duplicate videos merged', f'{groups} YouTube IDs stored twice in altcen; {total_rows - distinct} rows folded in')

    sub = 'AND c.source_id = ANY(%(S)s::int[])' if scope.subset else ''
    expected_links = scalar(old, f"""
        WITH kept AS (
            SELECT id, max(id) OVER (PARTITION BY extractor_data) AS kid FROM entity WHERE type = 'video'
        )
        SELECT count(*) FROM (
            SELECT DISTINCT c.source_id, k.kid FROM content c JOIN kept k ON k.id = c.video_id
            WHERE c.source_id IS NOT NULL {sub}
        ) x
    """, p)
    rep.same('content links: count', scalar(old, f"""
        SELECT count(*) FROM content c WHERE c.source_id IS NOT NULL AND c.video_id IS NOT NULL {sub}
    """, p), scalar(new, 'SELECT count(*) FROM content'), expected=expected_links)
    rep.same('videos without a source',
             scalar(old, f"""SELECT count(*) FROM entity e WHERE {scope.old_videos_no_dups}
                             AND NOT EXISTS (SELECT 1 FROM content c WHERE c.video_id = e.id)""", p),
             scalar(new, f"""SELECT count(*) FROM video v WHERE {scope.new_videos_no_dups}
                             AND NOT EXISTS (SELECT 1 FROM content c WHERE c.video_id = v.id)""", p))

    compare_aggs(rep, 'videos', old, new, 'entity', scope.old_videos_no_dups, 'video', scope.new_videos_no_dups,
                 VIDEO_AGGS, p)
    old_live = dict(rows(old, f'SELECT COALESCE(live_status, {NULL_SQL}), count(*) FROM entity WHERE {scope.old_videos_no_dups} GROUP BY 1', p))
    new_live = dict(rows(new, f'SELECT COALESCE(live_status, {NULL_SQL}), count(*) FROM video WHERE {scope.new_videos_no_dups} GROUP BY 1', p))
    rep.same('videos: live_status counts', old_live, new_live)

    n = scalar(new, f'SELECT count(*) FROM video WHERE {scope.new_videos_no_dups}', p)
    if n:
        pct = min(100.0, 100.0 * sample * 1.5 / n)
        ids = [r[0] for r in rows(new, f"""
            SELECT id FROM video TABLESAMPLE BERNOULLI ({pct}) REPEATABLE ({int(seed)})
            WHERE {scope.new_videos_no_dups} LIMIT {int(sample)}
        """, p)]
        compare_rows(rep, f'videos: {len(ids)} sampled rows', old, new, VIDEO_COLS, 'entity', scope.old_videos_no_dups,
                     'video', scope.new_videos_no_dups, p, windows_for_ids(sorted(ids), 'id', 'id'))
    if full:
        check_video_buckets(rep, old, new, scope)


def bucket_hashes(conn, side, frm, where, params):
    cols = ', '.join(f"coalesce(({c[side]})::text, '{NULL_MARK}')" for c in VIDEO_COLS)
    return {r[0]: (r[1], r[2]) for r in rows(conn, f"""
        SELECT id / {BUCKET}, count(*),
               md5(string_agg(md5(concat_ws(chr(31), {cols})), '' ORDER BY id))
        FROM {frm} WHERE {where} GROUP BY 1
    """, params)}


def check_video_buckets(rep, old, new, scope):
    started = time.time()
    print(f'  hashing every video in buckets of {BUCKET} ids...', flush=True)
    o = bucket_hashes(old, 1, 'entity', scope.old_videos_no_dups, scope.params)
    n = bucket_hashes(new, 2, 'video', scope.new_videos_no_dups, scope.params)
    bad = sorted(b for b in set(o) | set(n) if o.get(b) != n.get(b))
    if not bad:
        rep.add(PASS, f'videos: all {sum(c for c, _ in o.values())} rows', f'{len(o)} buckets identical ({time.time() - started:.0f}s)')
        return
    rep.add(FAIL, f'videos: {len(bad)} of {len(set(o) | set(n))} buckets differ', 'drilling into them:')
    windows = [(f'AND id >= {b * BUCKET} AND id < {(b + 1) * BUCKET}',) * 2 + ({},) for b in bad[:20]]
    compare_rows(rep, 'videos: differing buckets', old, new, VIDEO_COLS, 'entity', scope.old_videos_no_dups,
                 'video', scope.new_videos_no_dups, scope.params, windows)


def table_rows(conn, sql):
    cols = split_columns(sql.split(' FROM ')[0][len('SELECT '):])
    wrapped = f"SELECT {', '.join(f'({c.strip()})::text' for c in cols)} FROM {sql.split(' FROM ', 1)[1]}"
    return {r[0]: r for r in rows(conn, wrapped)}


def split_columns(cols):
    """Split a SELECT list on top-level commas (TRIM(x) and x::jsonb stay whole)."""
    out, depth, cur = [], 0, ''
    for ch in cols:
        depth += ch == '('
        depth -= ch == ')'
        if ch == ',' and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    return out + [cur]


def column_label(expr):
    """The column an expression reads: 'TRIM(cat_image)' -> 'cat_image', 'settings::jsonb' -> 'settings'."""
    names = re.findall(r'[A-Za-z_][A-Za-z_0-9]*', expr.split('::')[0])
    return names[-1] if names else expr.strip()


def check_webapp(rep, old, new):
    print('\n== webapp tables')
    for name, old_sql, new_sql, sensitive in WEBAPP:
        o = table_rows(old, old_sql)
        n = table_rows(new, new_sql)
        if o == n:
            rep.add(PASS, f'{name}: {len(o)} rows identical')
            continue
        labels = [column_label(c) for c in split_columns(new_sql.split(' FROM ')[0][len('SELECT '):])]
        gone, extra = sorted(set(o) - set(n)), sorted(set(n) - set(o))
        differ = sorted(k for k in set(o) & set(n) if o[k] != n[k])
        rep.add(FAIL, f'{name}: {len(differ)} differ, {len(gone)} missing, {len(extra)} extra', f'(altcen {len(o)}, ytac {len(n)})')
        for key in differ[:10]:
            cols = [i for i, (a, b) in enumerate(zip(o[key], n[key])) if a != b]
            if sensitive:
                print(f'         key {short(key, 30)}: columns {[labels[i] for i in cols]}')
            else:
                print(f'         key {short(key, 30)}: ' + '; '.join(
                    f'{labels[i]}: old {short(o[key][i], 40)} new {short(n[key][i], 40)}' for i in cols[:4]))
        for label, keys in (('missing in ytac', gone), ('extra in ytac', extra)):
            if keys:
                print(f'         {label} (keys): {[short(k, 30) for k in keys[:10]]}')


def check_ia(rep, old, new, skip_ia):
    print('\n== IA tables')
    if skip_ia:
        n = scalar(new, 'SELECT count(*) FROM ia_user') if exists(new, 'ia_user') else 0
        if n:
            rep.add(FAIL, 'ia_user empty (--skip-ia)', f'{n} rows, so IA keys were copied into this DB')
        else:
            rep.add(PASS, 'ia_user empty (--skip-ia)', 'no IA keys in this DB')
        return
    for table in ('ia_user', 'upload_attempt', 'ia_upload_log'):
        if not exists(new, table):
            rep.add(FAIL, f'{table}: exists in ytac', 'missing (import ran with --skip-ia-tables? pass --skip-ia)')
            return
    old_users = 'SELECT id, "user", name, COALESCE(success, 0), COALESCE(failure, 0), COALESCE(disable, false), '
    key = "md5(COALESCE(s3_access, '') || '|' || COALESCE(s3_secret, ''))"
    o = table_rows(old, f'{old_users}{key} FROM ia_user_new')
    n = table_rows(new, f'{old_users}{key} FROM ia_user')
    differ = sorted(k for k in set(o) & set(n) if o[k] != n[k])
    if o == n:
        rep.add(PASS, f'ia_user: {len(o)} accounts identical', '(keys compared by hash)')
    else:
        rep.add(FAIL, 'ia_user', f'altcen {len(o)}, ytac {len(n)}, {len(differ)} differ (ids {differ[:10]})')
    for table, by in (('upload_attempt', 'outcome'), ('ia_upload_log', 'log_code')):
        sql = f'SELECT count(*), COALESCE(max(id), 0), COALESCE(min(id), 0) FROM {table}'
        rep.same(f'{table}: count, max id, min id', tuple(rows(old, sql)[0]), tuple(rows(new, sql)[0]))
        by_sql = f'SELECT COALESCE({by}, {NULL_SQL}), count(*) FROM {table} GROUP BY 1'
        rep.same(f'{table}: counts by {by}', dict(rows(old, by_sql)), dict(rows(new, by_sql)))


FOREIGN_KEYS = """
    SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text, c.confdeltype::text
    FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
    WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
"""
DELETE_RULES = {'a': 'NO ACTION', 'r': 'RESTRICT', 'c': 'CASCADE', 'n': 'SET NULL', 'd': 'SET DEFAULT'}


def check_foreign_keys(rep, old, new):
    """The data can match while a constraint's delete rule is lost (playlist.user_id lost its ON DELETE
    CASCADE in ytac's first schema, and deleting a user with a playlist failed). Each foreign key ytac has
    is matched to altcen's by table, column and referenced table, since the constraint names can differ."""
    print('\n== foreign keys (delete rules)')
    old_rules = {(t, col, ref): rule for t, col, ref, rule in rows(old, FOREIGN_KEYS)}
    for t, col, ref, rule in sorted(rows(new, FOREIGN_KEYS)):
        name = f'{t}.{col} -> {ref}'
        if (t, col, ref) not in old_rules:
            rep.add(INFO, name, f'ON DELETE {DELETE_RULES[rule]} in ytac, no counterpart in altcen')
        elif old_rules[(t, col, ref)] == rule:
            rep.add(PASS, name, f'ON DELETE {DELETE_RULES[rule]}')
        else:
            rep.add(FAIL, name, f'altcen ON DELETE {DELETE_RULES[old_rules[(t, col, ref)]]}, '
                                f'ytac ON DELETE {DELETE_RULES[rule]}')


def check_sequences(rep, new):
    print('\n== sequences')
    last = dict(rows(new, 'SELECT sequencename, last_value FROM pg_sequences'))
    for table in SEQUENCES:
        if not exists(new, table):
            continue
        top = scalar(new, f'SELECT max(id) FROM {table}')
        value = last.get(f'{table}_id_seq')
        if top is None:
            rep.add(SKIP, f'{table}_id_seq', 'table is empty')
        elif value is None:
            rep.add(WARN, f'{table}_id_seq', f'no last_value visible (max id {top}); check by hand')
        elif value >= top:
            rep.add(PASS, f'{table}_id_seq', f'last_value {value} >= max id {top}')
        else:
            rep.add(FAIL, f'{table}_id_seq', f'last_value {value} < max id {top}: the next insert would collide')


def check_views(rep, old, new, merged):
    print('\n== materialized views (WARN only: altcen\'s are as old as its last refresh)')
    for view in VIEWS:
        if not exists(new, view):
            rep.add(FAIL, f'{view}: exists in ytac', 'missing; run ytac init --create-views and ytac refresh')
            continue
        has_id = scalar(new, "SELECT count(*) FROM information_schema.columns WHERE table_name = %(v)s AND column_name = 'id'",
                        {'v': view})
        count = 'count(DISTINCT id)' if has_id else 'count(*)'
        n_rows, n_ids = rows(new, f'SELECT count(*), {count} FROM {view}')[0]
        if not exists(old, view):
            rep.add(INFO, f'{view}', f'{n_rows} rows in ytac, no counterpart in altcen')
            continue
        o_rows, o_ids = rows(old, f'SELECT count(*), {count} FROM {view}')[0]
        if o_rows != o_ids:
            rep.add(INFO, f'{view}: repeats in altcen', f'{o_rows} rows but {o_ids} distinct ids')
        if n_rows != n_ids:
            rep.add(WARN, f'{view}: repeats in ytac', f'{n_rows} rows but {n_ids} distinct ids')
        # a merged duplicate video can drop out of mv_video
        if 0 <= o_ids - n_ids <= (merged if view == 'mv_video' else 0):
            rep.add(PASS, f'{view}: distinct ids', f'altcen {o_ids}, ytac {n_ids}')
        else:
            rep.add(WARN, f'{view}: distinct ids', f'altcen {o_ids}, ytac {n_ids}')


def check_schema(rep, new):
    print('\n== schema')
    version = scalar(new, "SELECT value FROM config WHERE id = 'version'")
    try:
        from ytac.migrate import SCHEMA_VERSION
    except ImportError:
        rep.add(INFO, 'ytac schema version', f'{version} (ytac is not installed here, so not compared)')
        return
    rep.same('ytac schema version', str(SCHEMA_VERSION), version)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--old', default=os.environ.get('OLD_DATABASE_URL'), help='altcen URL (or $OLD_DATABASE_URL)')
    ap.add_argument('--new', default=os.environ.get('NEW_DATABASE_URL'), help='ytac URL (or $NEW_DATABASE_URL)')
    ap.add_argument('--subset', action='store_true')
    ap.add_argument('--skip-ia', action='store_true')
    ap.add_argument('--sample', type=int, default=5000)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--no-views', action='store_true')
    ap.add_argument('--ids', help='compare only these video ids (comma separated), row by row')
    args = ap.parse_args()
    if not (args.old and args.new):
        ap.error('set OLD_DATABASE_URL and NEW_DATABASE_URL (or pass --old and --new)')

    old, new = connect(args.old), connect(args.new)
    print(f'altcen: {describe(old)}\nytac:   {describe(new)}')
    rep = Report()
    started = time.time()
    scope = Scope(old, new, args.subset)
    if args.ids:
        ids = sorted({int(i) for i in args.ids.split(',')})
        compare_rows(rep, f'videos: {len(ids)} chosen ids', old, new, VIDEO_COLS, 'entity', 'type = \'video\'',
                     'video', 'true', scope.params, windows_for_ids(ids, 'id', 'id'))
        sys.exit(1 if rep.counts.get(FAIL) else 0)
    check_schema(rep, new)
    check_foreign_keys(rep, old, new)
    check_sources(rep, old, new, scope)
    check_videos(rep, old, new, scope, args.sample, args.seed, args.full)
    check_webapp(rep, old, new)
    check_ia(rep, old, new, args.skip_ia)
    check_sequences(rep, new)
    if not (args.no_views or args.subset):
        check_views(rep, old, new, len(scope.params['D']))

    summary = ', '.join(f'{rep.counts.get(s, 0)} {s}' for s in (PASS, FAIL, WARN, INFO, SKIP))
    print(f'\n{summary} ({time.time() - started:.0f}s)')
    if rep.counts.get(FAIL):
        print('PARITY CHECK FAILED')
        sys.exit(1)
    print('parity check passed')


if __name__ == '__main__':
    main()
