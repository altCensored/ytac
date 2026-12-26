import random
import re
import time
from datetime import datetime, timedelta, timezone

import yt_dlp
from sqlalchemy import String, and_, cast, column, func, or_, select, text, Text, true, values
from sqlalchemy.orm import aliased, lazyload

from ytac import config, db, ytdl
from ytac.attempts import log_attempt


_ACTIVE_LIVE = frozenset(('is_live', 'is_upcoming', 'post_live'))
_LIVE_EXPIRY = timedelta(days=30)


def find(base, url=None):
    stmt = _query_video(base, url) if url else _query_videos()
    return base.session.execute(stmt).scalars().all()


# search shards, by the last character of the video ID. An 11-character ID carries 4 bits in its
# last character: 16 values, here four groups by the top two bits of the base64 index, named by their
# first character so they reuse the A/Q/g/w names of the channel shards. SHARD_OTHER is every ID
# ending in none of the 16 (a few odd IDs), so the five shards partition the table: every video is in
# exactly one, which is what lets parallel jobs share the work without a lock.
VIDEO_SHARDS = {'A': 'AEIM', 'Q': 'QUYc', 'g': 'gkos', 'w': '048w'}
_VIDEO_SHARD_CHARS = ''.join(VIDEO_SHARDS.values())


def video_shard_clause(shard):
    """SQL condition: the video's ID ends in a character of shard (A, Q, g, w or SHARD_OTHER)."""
    from ytac.sources import SHARD_OTHER  # sources imports videos, so not at module level
    last = func.right(db.Video.extractor_data, 1)
    if shard == SHARD_OTHER:
        return last.notin_(list(_VIDEO_SHARD_CHARS))
    return last.in_(list(VIDEO_SHARDS[shard]))


def _search_filters(stmt, days, min_views, max_duration, max_size, include_archived, include_found, shard=None):
    """The filters shared by search and search_terms."""
    if shard:
        stmt = stmt.where(video_shard_clause(shard))
    if days is not None:
        # yt-syncac compares its timestamp addeddate with the cutoff day's midnight, so the
        # cutoff day itself is included
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=days)
        stmt = stmt.where(db.Video.added_date >= cutoff)
    if min_views is not None:
        stmt = stmt.where(db.Video.view_count > min_views)
    if max_duration is not None:
        stmt = stmt.where(db.Video.duration < max_duration)
    if max_size is not None:
        stmt = stmt.where(db.Video.filesize_approx < max_size)
    if not include_archived:
        stmt = stmt.where(db.Video.ia_exists.is_(False)).where(db.Video.ac_exists.is_(False))
    if not include_found:
        stmt = stmt.where(db.Video.found.is_(False))
    return stmt


def _term_match(pattern, video=db.Video):
    """title, description or tags ILIKE pattern, or the video ID is the term. The three texts have a
    trigram index (db.VIDEO_TRGM_DDL), whose tags expression is this CAST(tags AS TEXT)."""
    return or_(
        video.title.ilike(pattern),
        video.description.ilike(pattern),
        cast(video.tags, Text).ilike(pattern),
        # exact, not ILIKE: a keyword stem must not hit random IDs
        video.extractor_data == func.btrim(pattern, '%'),
    )


def _words_match(term, video=db.Video):
    """Every word of term matches somewhere (_term_match), in any order: for a term typed by the
    user. Saved keywords stay phrases."""
    return and_(*(_term_match(f'%{w}%', video) for w in term.split() or [term]))


def search(base, term, days=None, min_views=3, max_duration=7200, max_size=4027000000,
           include_archived=False, include_found=False, limit=None, shard=None):
    """Videos with every word of term in title, description or tags: added in the
    last days days, more than min_views views, shorter than max_duration and smaller than
    max_size; not deleted, not on IA/AC and not marked found, unless included. shard limits it to
    one of the video-ID shards (VIDEO_SHARDS, SHARD_OTHER)."""
    base.session.execute(text('SET LOCAL statement_timeout = 0'))

    stmt = (
        select(db.Video)
        .where(db.Video.deleted.is_(False))
        .where(db.Video.allow.is_(True))
        .where(_words_match(term))
    )
    stmt = _search_filters(stmt, days, min_views, max_duration, max_size, include_archived, include_found, shard)
    if limit:
        stmt = stmt.limit(limit)

    return base.session.execute(stmt).scalars().all()


def search_terms(base, terms, days=None, min_views=3, max_duration=7200, max_size=4027000000,
                 include_archived=False, include_found=False, limit=None, shard=None):
    """search for many terms in one query. With days, the filters run first and every term is
    matched against what is left; without it, each term is looked up in the trigram indexes.
    Returns (video, term) pairs, each video once with the first (alphabetical) term it matches,
    ordered by term then id; limit caps the total. A term's % and _ are ILIKE wildcards, as in
    search."""
    if not terms:
        return []
    base.session.execute(text('SET LOCAL statement_timeout = 0'))

    t = values(column('term', String), name='t').data([(x,) for x in terms])
    filters = (days, min_views, max_duration, max_size, include_archived, include_found, shard)
    live = (db.Video.deleted.is_(False), db.Video.allow.is_(True))
    pattern = func.concat('%', t.c.term, '%')
    first = func.min(t.c.term)
    if days is not None:
        # the date cut leaves a small pool; index lookups would match all videos first (an hour+ for
        # hundreds of terms). MATERIALIZED stops PostgreSQL from reordering it back.
        # shortcut: cost is pool x terms, so a very large days is slow; pick by pool size if it matters
        pool = _search_filters(
            select(db.Video.id, db.Video.extractor_data, db.Video.title, db.Video.description, db.Video.tags).where(*live), *filters,
        ).cte('pool').prefix_with('MATERIALIZED')
        stmt = (
            select(db.Video, first)
            .select_from(pool)
            .join(t, _term_match(pattern, pool.c))
            .join(db.Video, db.Video.id == pool.c.id)
        )
    else:
        # one trigram index lookup per term (LATERAL: the pattern is the outer row's term), instead
        # of testing every term against every video; the filters then apply to the matches only. The
        # inner video is an alias, or it would correlate with the outer one. OFFSET 0 keeps the
        # subquery from being pulled up: PostgreSQL 18 then removes the self-join and is back to one
        # scan of video testing every term (seen in EXPLAIN).
        inner = aliased(db.Video, name='m_video')
        matched = select(inner.id).where(_term_match(pattern, inner)).offset(0).lateral('m')
        stmt = _search_filters(
            select(db.Video, first)
            .select_from(t)
            .join(matched, true())
            .join(db.Video, db.Video.id == matched.c.id)
            .where(*live),
            *filters,
        )
    stmt = stmt.group_by(db.Video.id).order_by(first, db.Video.id)
    if limit:
        stmt = stmt.limit(limit)

    return [(v, term) for v, term in base.session.execute(stmt).all()]


def apply_yt_error(video, exc):
    """Classify a yt-dlp error (ytdl.yt_error_code) and update the video, as yt-syncac's
    utils.yt_download_error: deleted or members-only marks it deleted; a live event or premiere
    sets is_upcoming, and deleted once the video was added 30+ days ago; age gates and other
    errors leave it unchanged. Returns the error_code."""
    code = ytdl.yt_error_code(exc)
    today = datetime.now(timezone.utc).date()
    deleted = code in ytdl.YT_DELETED_CODES
    if code == 'YTLiveEvent':
        video.live_status = 'is_upcoming'
        deleted = bool(video.added_date and today > video.added_date + _LIVE_EXPIRY)
    if deleted and not video.deleted:
        video.deleted = True
        video.deleted_date = today
        video.deleted_reason = ytdl.clean_yt_msg(str(exc))
        if video.published is None:
            video.published = today  # as yt-syncac, so a never-enriched deleted video has a date
    return code


def refresh(base, video):
    """Fetch one video's metadata with yt-dlp (base.ytdl_video) and store it, as yt-syncac's
    sync_video. A yt-dlp error is classified and applied by apply_yt_error and logged as an
    upload_attempt row (destination 'yt', job 'sync_video'). Sleeps YTAC_YDL_RL..RH seconds first,
    as yt-syncac before each fetch.

    Returns 'enriched', 'deleted', 'age_restricted', 'upcoming' or 'failed', or None if yt-dlp
    returned nothing.
    """
    base.log(f'[ytsync] Enriching metadata {video.extractor_data}')
    time.sleep(random.randint(config.YDL_RL, config.YDL_RH))
    started_at = datetime.now(timezone.utc)
    try:
        info = base.ytdl_video.extract_info(ytdl.video_url(video.extractor_data), download=False)
    except yt_dlp.DownloadError as e:
        # as yt-syncac's sync_video: classify, update the video, log every failure
        was_deleted = video.deleted
        code = apply_yt_error(video, e)
        log_attempt(
            base.session, video, destination='yt', outcome='yt_fail', job='sync_video',
            started_at=started_at, error_code=code, error_detail=str(e),
        )
        if video.deleted and not was_deleted:
            return 'deleted'
        if code in ytdl.YT_AGE_CODES:
            return 'age_restricted'
        if code == 'YTLiveEvent':
            return 'upcoming'
        base.warn(f'[ytsync] {code} enriching {video.extractor_data}: {ytdl.clean_yt_msg(str(e))}')
        return 'failed'
    if not info:
        return None
    _apply_video_metadata(video, info)
    base.session.commit()
    return 'enriched'


_VIDEO_ID = re.compile(r'(?:v=|youtu\.be/|shorts/|^)([A-Za-z0-9_-]{11})(?:[?&#/]|$)')


def video_id(text):
    """The 11-character YouTube ID in a bare ID or a watch/youtu.be/shorts URL, or None."""
    m = _VIDEO_ID.search(text.strip())
    return m.group(1) if m else None


def refresh_many(base, ids=(), search=None, limit=None):
    """Fetch metadata again (refresh) for the stored videos with these IDs and/or whose title,
    description or tags contain search, as yt-syncac's findsync -sr -r. Returns
    ({result: count}, ids not in the DB)."""
    stmt = select(db.Video)
    wanted = set(ids)
    conds = []
    if wanted:
        conds.append(db.Video.extractor_data.in_(wanted))
    if search:
        conds.append(_term_match(f'%{search}%'))
    if not conds:
        return {}, []
    stmt = stmt.where(or_(*conds)).order_by(db.Video.id)
    if limit:
        stmt = stmt.limit(limit)
    if search:
        # an ILIKE over every video takes ~80 s; a per-role statement_timeout must not apply
        base.session.execute(text('SET LOCAL statement_timeout = 0'))
    found = base.session.scalars(stmt).all()
    unknown = sorted(wanted - {v.extractor_data for v in found})
    counts = {}
    for video in found:
        result = refresh(base, video) or 'empty'
        counts[result] = counts.get(result, 0) + 1
    return counts, unknown


def enrich(base, source):
    today = datetime.now(timezone.utc).date()
    check_live = (
        source.check_live_last is None or
        (today - source.check_live_last).days >= base.live_check_days
    )
    needing_metadata = []

    for v in source.videos:
        if not v.allow or v.deleted:
            continue
        if v.description is None:
            needing_metadata.append(v)
        elif v.live_status in _ACTIVE_LIVE and check_live:
            needing_metadata.append(v)

    counts = dict.fromkeys(('enriched', 'deleted', 'age_restricted', 'upcoming', 'failed'), 0)
    for video in needing_metadata:
        result = refresh(base, video)
        if result:
            counts[result] += 1
    enriched, deleted, age_restricted, upcoming, failed = counts.values()

    if needing_metadata:
        base.log(
            f'[ytsync] enrich complete — enriched {enriched}, deleted {deleted}'
            + (f', age-restricted {age_restricted}' if age_restricted else '')
            + (f', upcoming {upcoming}' if upcoming else '')
            + (f', failed {failed}' if failed else '')
        )

    if check_live and any(v.live_status in _ACTIVE_LIVE for v in source.videos):
        source.check_live_last = today
        base.session.commit()


# --- query builders ---

def _query_videos():
    return select(db.Video).options(lazyload(db.Video.sources))


def _query_video(base, url):
    info = base.ytdl_video.extract_info(url, download=False)
    return _query_videos().where(db.Video.extractor_data == base.ytdl.get_data_from_info(info))


def _select_video(base, info):
    return _query_videos().where(db.Video.extractor_data == base.ytdl.get_data_from_info(info))


# --- pure data helpers ---

def _video_thumbnail(info):
    for quality in ('sddefault', 'hqdefault', 'mqdefault'):
        for t in (info.get('thumbnails') or []):
            url = t.get('url', '')
            if ('/' + quality + '.') in url and '?' not in url:
                return url
    return info.get('thumbnail')


def _apply_video_metadata(video, info):
    """Store a successful per-video fetch, as yt-syncac's _populate_video_from_info."""
    if info.get('channel') is None and info.get('uploader') is None:
        # yt-syncac's yt_limited; only ever set, as there. mv_video shows archived videos that
        # are deleted or limited
        video.limited = True
    # YouTube served the video, so it isn't deleted (yt-syncac sets yt_deleted False and prev now)
    if video.deleted:
        video.deleted = False
        video.deleted_date = None
        video.deleted_reason = None
    video.maint_yt_last = datetime.now(timezone.utc).date()
    video.title = info.get('title')
    # '' rather than NULL when yt-dlp gives none: enrich queues description IS NULL, so a NULL here
    # would fetch the video again on every sync (as yt-syncac 2026.10.29.5)
    video.description = info.get('description') or ''
    video.thumbnail_ytdlp = _video_thumbnail(info)
    video.tags = info.get('tags') or []
    video.category = (info.get('categories') or [None])[0]
    video.view_count = info.get('view_count')
    video.duration = info.get('duration')
    video.filesize_approx = info.get('filesize_approx')
    ud = info.get('upload_date')
    if ud:
        video.published = datetime.strptime(ud, '%Y%m%d').date()
    video.live_status = info.get('live_status')


def _create_video(base, info):
    # title and live status from the listing entry, as yt-syncac's create_video, so upcoming
    # streams are known before the per-video fetch
    video = db.Video(
        extractor_data=base.ytdl.get_data_from_info(info),
        added_date=datetime.now(timezone.utc).date(),
        title=info.get('title'),
        live_status=info.get('live_status') or 'not_live',
    )
    base.session.add(video)
    return video


def add_deleted(base, source, vid, meta):
    """Link video vid, known only from an archive, to the source, creating it as deleted if ytac has
    no row. meta has title, description, duration, published and optionally view_count. Never changes
    an existing row. Commits and returns 'created' or 'linked'."""
    video = base.session.execute(select(db.Video).where(db.Video.extractor_data == vid)).scalars().first()
    created = video is None
    if created:
        video = _create_video(base, {'id': vid, 'title': meta['title']})
        video.description = meta['description'] or ''
        video.duration = meta['duration']
        video.published = meta['published']
        video.view_count = meta.get('view_count')
        video.category = meta.get('category')
        video.deleted = True
        # the channel's date, else today (and 'unavailable' for a live one), as maint deleted writes:
        # the site doesn't show a video's date but sorts its latest deleted videos on it
        video.deleted_date = source.deleted_date or datetime.now(timezone.utc).date()
        video.deleted_reason = source.deleted_reason if source.deleted else 'unavailable'
    if video not in source.videos:
        source.videos.append(video)
    base.session.commit()
    return 'created' if created else 'linked'


def _info_video(base, info):
    video = base.session.execute(_select_video(base, info)).scalars().first()
    if not video:
        video = _create_video(base, info)
    return video
