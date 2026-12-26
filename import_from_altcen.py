#!/usr/bin/env python3
"""Migrate altcen production DB to a ytac DB.

Needs psycopg2 (pip install "ytac[import]"); ytac itself uses psycopg 3.

Timestamps: altcen's naive timestamps are read as UTC (the new-DB session runs in UTC).
The old DB is read in one REPEATABLE READ snapshot, so rows written during the import (yt-syncac,
the app) can't leave content pointing at videos that weren't copied; stop the writers anyway, or
their changes are lost. Big tables are read in id order (keyset), not with OFFSET.
Each source keeps its schedule (yt-syncac's next becomes sync_next). Videos stored twice under one
YouTube ID (altcen's entity key includes extractor_key) are merged into one row (merge_videos).
upload_attempt is copied as the live upload log; ia_upload_log (retired 2026-10-28) is
copied unchanged as a frozen archive.

Usage:
    python import_from_altcen.py <old_db_url> <new_db_url> [--reset] [--limit=N] [--skip-core] [--skip-webapp] [--skip-ia-tables] [--ia-tables]

    --reset        Truncate ytac tables first (safe to re-run for repeated test migrations)
    --limit=N      Import only the first N sources and their associated videos/content
                   (useful for quick test runs without waiting for a full migration)
    --skip-core    Skip source/video/content migration
    --skip-webapp  Skip webapp table migration (category, language, users, playlists, etc.)
    --skip-ia-tables  Skip ia_user, upload_attempt and ia_upload_log; use for test DBs, so the
                   IA S3 keys in ia_user are not copied
    --ia-tables    Migrate only ia_user, upload_attempt and ia_upload_log (skip core and webapp)

Example:
    python import_from_altcen.py postgresql://u:p@host/altcen postgresql://u:p@host/ytac --reset
    python import_from_altcen.py postgresql://u:p@host/altcen postgresql://u:p@host/ytac --reset --limit=10
    python import_from_altcen.py postgresql://u:p@host/altcen postgresql://u:p@host/ytac --reset --ia-tables
"""
import json
import sys
from datetime import date, datetime, timezone

import psycopg2
import psycopg2.extras

from ytac.migrate import UPLOAD_LOG_DDL


BATCH = 1000


def _tags(raw):
    if not raw:
        return None
    parts = [t.strip() for t in raw.split(',') if t.strip()]
    return json.dumps(parts) if parts else None


def _date(ts):
    if ts is None or ts.year < 2000:
        return None
    return ts.date() if isinstance(ts, datetime) else ts


def _json(val):
    return psycopg2.extras.Json(val) if val is not None else None


def _sync_next(ts):
    """yt-syncac's next (naive UTC) as sync_next; its year-1 'sync now' sentinel becomes NULL."""
    if ts is None or ts.year < 2000:
        return None
    return ts.replace(tzinfo=timezone.utc)


# --- reset ---

def reset_core(new):
    print('[reset] truncating core tables...', flush=True)
    with new.cursor() as cur:
        cur.execute("TRUNCATE content, video, source RESTART IDENTITY CASCADE")
    new.commit()
    print('[reset] done', flush=True)


def reset_webapp(new):
    print('[reset] truncating webapp tables...', flush=True)
    with new.cursor() as cur:
        cur.execute("""
            TRUNCATE playlist, altcen_user,
                     email_list, crypto, find_text,
                     category, language, translation, counter
            RESTART IDENTITY CASCADE
        """)
    new.commit()
    print('[reset] done', flush=True)


def create_ia_tables(new):
    with new.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS ia_user (
                id           SERIAL PRIMARY KEY,
                "user"       VARCHAR NOT NULL,
                name         VARCHAR,
                s3_access    VARCHAR,
                s3_secret    VARCHAR,
                success      INTEGER NOT NULL DEFAULT 0,
                failure      INTEGER NOT NULL DEFAULT 0,
                disable      BOOLEAN NOT NULL DEFAULT FALSE,
                last_slowdown_at TIMESTAMPTZ,
                cooldown_until   TIMESTAMPTZ,
                CONSTRAINT uq_ia_user_user UNIQUE ("user")
            )
        """)
        for stmt in UPLOAD_LOG_DDL:
            cur.execute(stmt)
    new.commit()
    print('[ia tables] schema ensured', flush=True)


def reset_ia_tables(new):
    print('[reset] truncating ia tables...', flush=True)
    with new.cursor() as cur:
        cur.execute("TRUNCATE upload_attempt, ia_upload_log, ia_user RESTART IDENTITY CASCADE")
    new.commit()
    print('[reset] done', flush=True)


# --- core ---

def migrate_sources(old, new, limit=None):
    sql = """
        SELECT
            e.id,
            s.ytc_id                                        AS extractor_data,
            'https://www.youtube.com/channel/' || s.ytc_id  AS url,
            e.allow,
            s.delta,
            s.ytc_title                                     AS title,
            s.ytc_description                               AS description,
            s.ytc_thumbnail                                 AS thumbnail_ytdlp,
            s.ytc_thumbnailurl                              AS thumbnail_ytapi,
            s.ytc_addeddate                                 AS added_date,
            s.ytc_customurl                                 AS uploader_id,
            s.ytc_subscribercount                           AS channel_follower_count,
            s.ytc_publishedat                               AS published_at,
            s.ytc_viewcount                                 AS view_count,
            s.ytc_videocount                                AS video_count,
            COALESCE(s.ytc_deleted,      false)             AS deleted,
            COALESCE(s.ytc_archive,      false)             AS archive_full,
            COALESCE(s.ytc_partarchive,  false)             AS archive_part,
            COALESCE(s.ytc_latestarchive,false)             AS archive_latest,
            COALESCE(s.was_full,         false)             AS archive_full_was,
            COALESCE(s.was_part,         false)             AS archive_part_was,
            s.ytc_deleteddate                               AS deleted_date,
            s.next                                          AS sync_next
        FROM source s
        JOIN entity e ON e.id = s.id
        WHERE s.ytc_id IS NOT NULL
        ORDER BY e.id
    """
    if limit:
        sql += f' LIMIT {int(limit)}'
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql)
        rows = cur.fetchall()

    print(f'[sources] migrating {len(rows)}...', flush=True)

    # sources already deleted: yt-syncac refreshed their videos' IA/AC state when it deleted them,
    # so mark them done (import date) for ytac-archive's maint deleted-sources, which then only
    # takes channels deleted after the import
    today = datetime.now(timezone.utc).date()
    data = []
    for r in rows:
        data.append({
            'id':                     r['id'],
            'extractor_data':         r['extractor_data'],
            'url':                    r['url'],
            'allow':                  r['allow'],
            'sync_next':              _sync_next(r['sync_next']),
            'delta':                  r['delta'],
            'title':                  r['title'],
            'description':            r['description'],
            'thumbnail_ytdlp':        r['thumbnail_ytdlp'],
            'thumbnail_ytapi':        r['thumbnail_ytapi'],
            'added_date':             _date(r['added_date']),
            'uploader_id':            r['uploader_id'],
            'channel_follower_count': r['channel_follower_count'],
            'published_at':           r['published_at'],
            'view_count':             r['view_count'],
            'video_count':            r['video_count'],
            'deleted':                r['deleted'],
            'archive_full':           r['archive_full'],
            'archive_part':           r['archive_part'],
            'archive_latest':         r['archive_latest'],
            'archive_full_was':       r['archive_full_was'],
            'archive_part_was':       r['archive_part_was'],
            'deleted_date':           _date(r['deleted_date']),
            'maint_ia_last':          today if r['deleted'] else None,
            'maint_ac_last':          today if r['deleted'] else None,
        })

    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO source (
                id, extractor_data, url, allow,
                sync_next, delta,
                title, description, thumbnail_ytdlp, thumbnail_ytapi,
                added_date, uploader_id, channel_follower_count,
                published_at, view_count, video_count,
                deleted, archive_full, archive_part, archive_latest,
                archive_full_was, archive_part_was,
                deleted_date, maint_ia_last, maint_ac_last
            ) VALUES %s
        """, [
            (
                d['id'], d['extractor_data'],
                d['url'], d['allow'], d['sync_next'], d['delta'],
                d['title'], d['description'], d['thumbnail_ytdlp'], d['thumbnail_ytapi'],
                d['added_date'], d['uploader_id'], d['channel_follower_count'],
                d['published_at'], d['view_count'], d['video_count'],
                d['deleted'], d['archive_full'], d['archive_part'], d['archive_latest'],
                d['archive_full_was'], d['archive_part_was'],
                d['deleted_date'], d['maint_ia_last'], d['maint_ac_last'],
            )
            for d in data
        ], page_size=BATCH)
    new.commit()
    print(f'[sources] done: {len(data)}', flush=True)

    return [d['id'] for d in data]


_VIDEO_SELECT = """
    SELECT
        id,
        extractor_data,
        allow,
        title,
        description,
        thumbnail        AS thumbnail_ytdlp,
        thumbnail_ac,
        tags,
        category,
        yt_views         AS view_count,
        published,
        duration,
        ac_views         AS view_count_ac,
        filesize_approx,
        yt_deleted_date  AS deleted_date,
        yt_error_message AS deleted_reason,
        live_status,
        videofile,
        addeddate        AS added_date,
        prev             AS maint_yt_last,
        COALESCE(yt_limited,     false)   AS limited,
        COALESCE(yt_deleted,     false)   AS deleted,
        COALESCE(exists_ac,      false)   AS ac_exists,
        COALESCE(exists_ac_mkv,  false)   AS ac_exists_mkv,
        COALESCE(exists_ia,      false)   AS ia_exists,
        COALESCE(novideo_ia,     false)   AS ia_novideo,
        COALESCE(restricted_ia,  false)   AS ia_restricted,
        COALESCE(loggedin_ia,    false)   AS ia_loggedin,
        COALESCE(uploaderother_ia, false) AS ia_uploadother,
        COALESCE(dark_ia,        false)   AS ia_dark,
        COALESCE(found,          false)   AS found
    FROM entity
    WHERE type = 'video'
"""

_IA_FIELDS = ('ia_exists', 'ia_novideo', 'ia_restricted', 'ia_loggedin', 'ia_uploadother', 'ia_dark')
_AC_FIELDS = ('ac_exists', 'ac_exists_mkv', 'thumbnail_ac', 'view_count_ac', 'videofile')


def merge_videos(rows):
    """One row for videos stored more than once under the same YouTube ID.

    Returns (merged row, ids of the other rows). The newest row (highest id) is kept, as the
    latest YouTube state; the IA fields come from the newest row on IA and the AC fields from the
    newest row on AC, and limited/found are kept if any row has them.
    """
    rows = sorted(rows, key=lambda r: r['id'])
    merged = dict(rows[-1])
    on_ia = [r for r in rows if r['ia_exists']]
    if on_ia:
        merged.update({f: on_ia[-1][f] for f in _IA_FIELDS})
    on_ac = [r for r in rows if r['ac_exists']]
    if on_ac:
        merged.update({f: on_ac[-1][f] for f in _AC_FIELDS})
    for f in ('limited', 'found'):
        merged[f] = any(r[f] for r in rows)
    return merged, [r['id'] for r in rows[:-1]]


def find_duplicate_videos(old):
    """{extractor_data: merged row} and {dropped id: kept id} for videos stored more than once."""
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(_VIDEO_SELECT + """
            AND extractor_data IN (
                SELECT extractor_data FROM entity WHERE type = 'video'
                GROUP BY extractor_data HAVING count(*) > 1
            )
        """)
        rows = cur.fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(r['extractor_data'], []).append(r)
    merged, remap = {}, {}
    for extractor_data, group in groups.items():
        row, dropped = merge_videos(group)
        merged[extractor_data] = row
        remap.update(dict.fromkeys(dropped, row['id']))
        print(f'[videos] duplicate {extractor_data}: ids {sorted(r["id"] for r in group)} '
              f'merged into {row["id"]}', flush=True)
    return merged, remap


def migrate_videos(old, new, source_ids=None, duplicates=None):
    """Copy videos in id order. duplicates (find_duplicate_videos' merged rows) are inserted once,
    as the merged row, when the first of their rows comes up."""
    duplicates = duplicates or {}
    video_filter = (
        'AND id IN (SELECT video_id FROM content WHERE source_id = ANY(%s))'
        if source_ids else ''
    )
    count_params = (source_ids,) if source_ids else ()
    with old.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) FROM entity WHERE type = 'video' {video_filter}",
            count_params,
        )
        total = cur.fetchone()[0]
    print(f'[videos] migrating {total}...', flush=True)

    last_id = 0
    done = 0
    merged_done = set()
    while True:
        with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                _VIDEO_SELECT + f" {video_filter} AND id > %s ORDER BY id LIMIT %s",
                ((source_ids, last_id, BATCH) if source_ids else (last_id, BATCH)),
            )
            rows = cur.fetchall()

        if not rows:
            break
        last_id = rows[-1]['id']
        done += len(rows)

        batch = []
        for r in rows:
            if r['extractor_data'] in duplicates:
                if r['extractor_data'] in merged_done:
                    continue
                merged_done.add(r['extractor_data'])
                r = duplicates[r['extractor_data']]
            batch.append(r)

        data = [
            (
                r['id'], r['extractor_data'], r['allow'],
                r['title'], r['description'], r['thumbnail_ytdlp'], r['thumbnail_ac'],
                _tags(r['tags']), r['category'],
                r['view_count'], _date(r['published']), r['duration'],
                r['view_count_ac'], r['filesize_approx'],
                _date(r['deleted_date']), r['deleted_reason'],
                r['live_status'],
                r['videofile'],
                _date(r['added_date']),
                _date(r['maint_yt_last']),
                r['limited'], r['deleted'],
                r['ac_exists'], r['ac_exists_mkv'],
                r['ia_exists'], r['ia_novideo'],
                r['ia_restricted'], r['ia_loggedin'], r['ia_uploadother'], r['ia_dark'],
                r['found'],
            )
            for r in batch
        ]

        with new.cursor() as cur:
            psycopg2.extras.execute_values(cur, """
                INSERT INTO video (
                    id, extractor_data, allow,
                    title, description, thumbnail_ytdlp, thumbnail_ac,
                    tags, category,
                    view_count, published, duration,
                    view_count_ac, filesize_approx,
                    deleted_date, deleted_reason,
                    live_status,
                    videofile,
                    added_date,
                    maint_yt_last,
                    limited, deleted,
                    ac_exists, ac_exists_mkv,
                    ia_exists, ia_novideo,
                    ia_restricted, ia_loggedin, ia_uploadother, ia_dark,
                    found
                ) VALUES %s
            """, data, page_size=BATCH)
        new.commit()

        print(f'[videos] {done}/{total}', flush=True)

    print('[videos] done', flush=True)


def migrate_content(old, new, source_ids=None, remap=None):
    """Copy the source-video links in key order. remap ({dropped id: kept id}, from
    find_duplicate_videos) points links of merged videos at the kept row."""
    remap = remap or {}
    source_filter = 'AND source_id = ANY(%s)' if source_ids else ''
    count_params = (source_ids,) if source_ids else ()
    with old.cursor() as cur:
        cur.execute(
            f'SELECT COUNT(*) FROM content WHERE source_id IS NOT NULL AND video_id IS NOT NULL {source_filter}',
            count_params,
        )
        total = cur.fetchone()[0]
    print(f'[content] migrating {total}...', flush=True)

    last = (0, 0)
    done = 0
    while True:
        with old.cursor() as cur:
            cur.execute(f"""
                SELECT source_id, video_id FROM content
                WHERE source_id IS NOT NULL AND video_id IS NOT NULL
                {source_filter}
                AND (source_id, video_id) > (%s, %s)
                ORDER BY source_id, video_id
                LIMIT %s
            """, ((source_ids, *last, BATCH * 5) if source_ids else (*last, BATCH * 5)))
            rows = cur.fetchall()

        if not rows:
            break
        last = rows[-1]

        with new.cursor() as cur:
            psycopg2.extras.execute_values(cur, """
                INSERT INTO content (source_id, video_id) VALUES %s
                ON CONFLICT DO NOTHING
            """, [(s, remap.get(v, v)) for s, v in rows], page_size=BATCH * 5)
        new.commit()

        done += len(rows)
        print(f'[content] {done}/{total}', flush=True)

    print('[content] done', flush=True)


def reset_core_sequences(new):
    with new.cursor() as cur:
        cur.execute("SELECT setval('source_id_seq', (SELECT MAX(id) FROM source))")
        cur.execute("SELECT setval('video_id_seq',  (SELECT MAX(id) FROM video))")
    new.commit()
    print('[sequences] core reset', flush=True)


# --- webapp ---

def migrate_category(old, new):
    with old.cursor() as cur:
        cur.execute("SELECT cat_id, cat_name, TRIM(cat_image) FROM category ORDER BY cat_id")
        rows = cur.fetchall()
    print(f'[category] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, "INSERT INTO category (id, name, icon) VALUES %s", rows)
    new.commit()
    print('[category] done', flush=True)


def migrate_language(old, new):
    with old.cursor() as cur:
        cur.execute("""
            SELECT lang_id, lang_name, lang_code, lang_image, lang_image_css, lang_tagstring
            FROM language ORDER BY lang_id
        """)
        rows = cur.fetchall()
    print(f'[language] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO language (id, name, code, flag, flag_icon, tag_filter) VALUES %s
        """, rows)
    new.commit()
    print('[language] done', flush=True)


def migrate_translation(old, new):
    with old.cursor() as cur:
        cur.execute("SELECT varname, en, de, es, fr, pt, nl, it, se FROM translation")
        rows = cur.fetchall()
    print(f'[translation] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO translation (varname, en, de, es, fr, pt, nl, it, se) VALUES %s
        """, rows)
    new.commit()
    print('[translation] done', flush=True)


def migrate_counter(old, new):
    with old.cursor() as cur:
        cur.execute("SELECT hash FROM counter")
        rows = cur.fetchall()
    print(f'[counter] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, "INSERT INTO counter (hash) VALUES %s", rows)
    new.commit()
    print('[counter] done', flush=True)


def migrate_crypto(old, new):
    with old.cursor() as cur:
        cur.execute("SELECT id, name, tag, address FROM crypto ORDER BY id")
        rows = cur.fetchall()
    print(f'[crypto] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO crypto (id, name, tag, address) VALUES %s
        """, rows)
    new.commit()
    print('[crypto] done', flush=True)


def migrate_find_text(old, new):
    with old.cursor() as cur:
        cur.execute('''SELECT DISTINCT ON (lower(term)) term FROM find_text
                       ORDER BY lower(term), term COLLATE "C" DESC''')
        rows = cur.fetchall()
    print(f'[find_text] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO find_text (term) VALUES %s
        """, rows)
    new.commit()
    print('[find_text] done', flush=True)


def migrate_email_list(old, new):
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT id, email, username,
                   email_source, email_subscribed, email_action,
                   created_date, email_lastsent_date, updated
            FROM email_list ORDER BY id
        """)
        rows = cur.fetchall()
    print(f'[email_list] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO email_list (
                id, email, username,
                source, subscribed, action,
                created, last_sent, updated
            ) VALUES %s
        """, [(
            r['id'], r['email'], r['username'],
            r['email_source'], r['email_subscribed'], r['email_action'],
            r['created_date'], r['email_lastsent_date'], r['updated'],
        ) for r in rows])
    new.commit()
    print('[email_list] done', flush=True)


def migrate_users(old, new):
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT id, email, email_verified, email_subscribed, email_action,
                   password, watched, watchlater,
                   created_date, email_verified_date, email_lastsent_date, updated,
                   navtabs, navtabs_index,
                   username, description, public, view_counter, contributor,
                   settings, featured_playlist
            FROM altcen_user ORDER BY id
        """)
        rows = cur.fetchall()
    print(f'[altcen_user] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO altcen_user (
                id, email, email_verified, email_subscribed, email_action,
                password, watched, watchlater,
                created_date, email_verified_date, email_lastsent_date, updated,
                navtabs, navtabs_index,
                username, description, public, view_counter, contributor,
                settings, featured_playlist
            ) VALUES %s
        """, [(
            r['id'], r['email'], r['email_verified'], r['email_subscribed'], r['email_action'],
            r['password'], r['watched'], r['watchlater'],
            r['created_date'], r['email_verified_date'], r['email_lastsent_date'], r['updated'],
            r['navtabs'], r['navtabs_index'],
            r['username'], r['description'], r['public'], r['view_counter'], r['contributor'],
            _json(r['settings']), _json(r['featured_playlist']),
        ) for r in rows], page_size=BATCH)
    new.commit()
    print('[altcen_user] done', flush=True)


def migrate_playlists(old, new):
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT id, hashid, title, description, videos, video_count,
                   created, updated, public, view_counter,
                   user_id, featured_video, featured_video_id
            FROM playlist ORDER BY id
        """)
        rows = cur.fetchall()
    print(f'[playlist] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO playlist (
                id, hashid, title, description, videos, video_count,
                created, updated, public, view_counter,
                user_id, featured_video, featured_video_id
            ) VALUES %s
        """, [(
            r['id'], r['hashid'], r['title'], r['description'], r['videos'], r['video_count'],
            r['created'], r['updated'], r['public'], r['view_counter'],
            r['user_id'], _json(r['featured_video']), r['featured_video_id'],
        ) for r in rows])
    new.commit()
    print('[playlist] done', flush=True)


def reset_webapp_sequences(new):
    with new.cursor() as cur:
        cur.execute("SELECT setval('altcen_user_id_seq', (SELECT MAX(id) FROM altcen_user))")
        cur.execute("SELECT setval('playlist_id_seq',    (SELECT MAX(id) FROM playlist))")
        cur.execute("SELECT setval('email_list_id_seq',  (SELECT MAX(id) FROM email_list))")
        cur.execute("SELECT setval('crypto_id_seq',      (SELECT MAX(id) FROM crypto))")
        cur.execute("SELECT setval('language_id_seq',    (SELECT MAX(id) FROM language))")
    new.commit()
    print('[sequences] webapp reset', flush=True)


# --- ia tables ---

def migrate_ia_user(old, new):
    with old.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("""
            SELECT id, "user", name, s3_access, s3_secret,
                   COALESCE(success, 0) AS success,
                   COALESCE(failure, 0) AS failure,
                   COALESCE(disable, false) AS disable
            FROM ia_user_new
            ORDER BY id
        """)
        rows = cur.fetchall()
    print(f'[ia_user] migrating {len(rows)}...', flush=True)
    with new.cursor() as cur:
        psycopg2.extras.execute_values(cur, """
            INSERT INTO ia_user (id, "user", name, s3_access, s3_secret, success, failure, disable)
            VALUES %s
        """, [(
            r['id'], r['user'], r['name'], r['s3_access'], r['s3_secret'],
            r['success'], r['failure'], r['disable'],
        ) for r in rows], page_size=BATCH)
    new.commit()
    print(f'[ia_user] done: {len(rows)}', flush=True)


def _copy_log_table(old, new, table, columns):
    """Copy a log table unchanged, in id order. Naive timestamps land as UTC (session timezone)."""
    col_sql = ', '.join(f'"{c}"' for c in columns)
    with old.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        total = cur.fetchone()[0]
    print(f'[{table}] migrating {total}...', flush=True)

    last_id = 0
    done = 0
    while True:
        with old.cursor() as cur:
            cur.execute(
                f"SELECT {col_sql} FROM {table} WHERE id > %s ORDER BY id LIMIT %s",
                (last_id, BATCH),
            )
            rows = cur.fetchall()
        if not rows:
            break
        with new.cursor() as cur:
            psycopg2.extras.execute_values(
                cur, f"INSERT INTO {table} ({col_sql}) VALUES %s", rows, page_size=BATCH,
            )
        new.commit()
        last_id = rows[-1][0]
        done += len(rows)
        print(f'[{table}] {done}...', flush=True)

    print(f'[{table}] done: {done}', flush=True)


def migrate_upload_attempt(old, new):
    _copy_log_table(old, new, 'upload_attempt', [
        'id', 'extractor_id', 'destination', 'outcome', 'error_code', 'error_detail',
        'skip_reason', 'job', 'ia_user', 'actual_proxy', 'started_at', 'finished_at',
        'video_duration', 'video_filesize', 'hostname',
    ])


def migrate_ia_upload_log(old, new):
    _copy_log_table(old, new, 'ia_upload_log', [
        'id', 'date', 'extractor_id', 'log_code', 'hostname', 'ip_add', 'job', 'user',
        'proxy', 'log_full', 'video_duration', 'ia_status_code', 'video_filesize',
    ])


def reset_ia_sequences(new):
    with new.cursor() as cur:
        cur.execute("SELECT setval('ia_user_id_seq',       (SELECT MAX(id) FROM ia_user))")
        cur.execute("SELECT setval('ia_upload_log_id_seq', (SELECT MAX(id) FROM ia_upload_log))")
        cur.execute("SELECT setval('upload_attempt_id_seq', (SELECT MAX(id) FROM upload_attempt))")
    new.commit()
    print('[sequences] ia tables reset', flush=True)


# --- main ---

def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    flags = [a for a in sys.argv[1:] if a.startswith('--')]

    if len(args) != 2:
        print(f'Usage: {sys.argv[0]} <old_db_url> <new_db_url> [--reset] [--limit=N] [--skip-core] [--skip-webapp] [--skip-ia-tables] [--ia-tables]')
        sys.exit(1)

    limit = None
    for f in flags:
        if f.startswith('--limit='):
            limit = int(f.split('=', 1)[1])

    ia_only = '--ia-tables' in flags
    skip_core = '--skip-core' in flags
    skip_webapp = '--skip-webapp' in flags
    skip_ia = '--skip-ia-tables' in flags
    if ia_only and skip_ia:
        print('--ia-tables and --skip-ia-tables are mutually exclusive')
        sys.exit(1)

    # no statement_timeout: the role used (altcen) has 30 s, and a big batch or the duplicate
    # check can outlast it
    old = psycopg2.connect(args[0], options='-c statement_timeout=0')
    # one snapshot for the whole read, so the copied tables agree with each other
    old.set_session(isolation_level='REPEATABLE READ', readonly=True)
    new = psycopg2.connect(args[1], options='-c timezone=UTC -c statement_timeout=0')

    try:
        if not skip_ia:
            create_ia_tables(new)

        if '--reset' in flags:
            if not ia_only and not skip_core:
                reset_core(new)
            if not ia_only and not skip_webapp:
                reset_webapp(new)
            if not skip_ia:
                reset_ia_tables(new)

        if not ia_only:
            if not skip_core:
                source_ids = migrate_sources(old, new, limit=limit)
                duplicates, remap = find_duplicate_videos(old)
                migrate_videos(old, new, source_ids=(source_ids if limit else None),
                               duplicates=duplicates)
                migrate_content(old, new, source_ids=(source_ids if limit else None), remap=remap)
                reset_core_sequences(new)

            if not skip_webapp:
                migrate_category(old, new)
                migrate_language(old, new)
                migrate_translation(old, new)
                migrate_counter(old, new)
                migrate_crypto(old, new)
                migrate_find_text(old, new)
                migrate_email_list(old, new)
                migrate_users(old, new)
                migrate_playlists(old, new)
                reset_webapp_sequences(new)

        if not skip_ia:
            migrate_ia_user(old, new)
            migrate_upload_attempt(old, new)
            migrate_ia_upload_log(old, new)
            reset_ia_sequences(new)

        print('Migration complete.', flush=True)
    except Exception:
        new.rollback()
        raise
    finally:
        old.close()
        new.close()


if __name__ == '__main__':
    main()
