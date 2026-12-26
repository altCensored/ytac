import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone

import yt_dlp
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import lazyload

from ytac import db, innertube, ytapi, ytdl
from ytac import videos as video_module

# how often an emptied channel is listed again; its own delta applies once videos are back
EMPTIED_RECHECK = timedelta(days=30)


def add(base, url, delta):
    """Track a new source. Returns it, or None if it is already tracked.
    yt-dlp errors (URL can't be fetched) are raised, not reported as 'already tracked'."""
    try:
        if base.session.execute(_query_source(base, url)).scalars().first() is not None:
            return None
        if re.fullmatch(r'UC[\w-]{22}', url):    # yt-dlp takes no bare id
            url = f'https://www.youtube.com/channel/{url}'
        info = base.ytdl.extract_info(url, download=False)
        info = _prefer_channel_info(base, info)
        source = _create_source(base, info, delta)
        _apply_source_metadata(source, info)
        _enrich_source(base, source)
        base.session.commit()
        if source.extractor_data.startswith('UC'):
            upload_channel_image(base, source)
        return source
    except IntegrityError:
        base.session.rollback()
        return None
    except yt_dlp.DownloadError:
        base.session.rollback()
        raise


def add_deleted(base, channel_id, meta, delta=timedelta(days=5)):
    """Track a channel YouTube no longer has, from metadata an archive gave: deleted as
    'unavailable' with no deletion date (it isn't known), disabled, no archive level. meta takes yt-dlp's names (channel, description, tags,
    uploader_id, channel_follower_count); only channel is needed. Asks nothing of YouTube.
    Returns the source, or None if it is already tracked."""
    if not re.fullmatch(r'UC[\w-]{22}', channel_id):
        raise ValueError(f'not a channel id: {channel_id!r}')
    if base.session.execute(_query_source(base, channel_id)).scalars().first() is not None:
        return None
    source = db.Source(extractor_data=channel_id, url=f'https://www.youtube.com/channel/{channel_id}',
                       delta=delta, added_date=datetime.now(timezone.utc).date(),
                       allow=False, deleted=True, deleted_reason='unavailable')
    _apply_source_metadata(source, {**meta, 'id': channel_id})
    base.session.add(source)
    base.session.commit()
    return source


def remove(base, url):
    """Delete the source and those of its videos that no other source links. No other row is
    touched. Returns False if url isn't tracked."""
    source = base.session.execute(_query_source(base, url)).scalars().first()
    if not source:
        return False
    own = [video.id for video in source.videos]
    base.session.delete(source)
    base.session.flush()
    base.session.execute(text("DELETE FROM video v WHERE v.id = ANY(:own)"
                              " AND NOT EXISTS (SELECT 1 FROM content c WHERE c.video_id = v.id)"), {'own': own})
    base.session.commit()
    return True


def find(base, url=None):
    stmt = _query_source(base, url) if url else _query_sources()
    return base.session.execute(stmt).scalars().all()


def find_maint_status(base, never_yt=False, before_yt=None,
                      never_ia=False, before_ia=None,
                      never_ac=False, before_ac=None):
    stmt = _query_sources()
    if never_yt:
        stmt = stmt.where(db.Source.maint_yt_last.is_(None))
    elif before_yt:
        stmt = stmt.where(
            or_(db.Source.maint_yt_last.is_(None), db.Source.maint_yt_last < before_yt)
        )
    if never_ia:
        stmt = stmt.where(db.Source.maint_ia_last.is_(None))
    elif before_ia:
        stmt = stmt.where(
            or_(db.Source.maint_ia_last.is_(None), db.Source.maint_ia_last < before_ia)
        )
    if never_ac:
        stmt = stmt.where(db.Source.maint_ac_last.is_(None))
    elif before_ac:
        stmt = stmt.where(
            or_(db.Source.maint_ac_last.is_(None), db.Source.maint_ac_last < before_ac)
        )
    return base.session.execute(stmt).scalars().all()


# Shards split the sources among the sync timers by the last character of the ID. A channel ID
# (UC + 22 characters) can only end in one of these four. A playlist ID can end in anything, so
# 'other' takes every source whose ID ends in none of them (in practice the PL… playlists).
SHARDS = ('A', 'Q', 'g', 'w')
SHARD_OTHER = 'other'


def shard_clause(shard):
    """SQL condition selecting the sources of one shard."""
    if shard == SHARD_OTHER:
        return func.right(db.Source.extractor_data, 1).notin_(SHARDS)
    return db.Source.extractor_data.like(f'%{shard}')


def in_shard(source, shard):
    """The same test on a loaded source; no shard means every source."""
    if not shard:
        return True
    last = source.extractor_data[-1:] if source.extractor_data else ''
    return last not in SHARDS if shard == SHARD_OTHER else last == shard


def find_filtered(base, url=None, deleted=False, disabled=False, archive=None, shard=None):
    if url:
        return find(base, url)
    stmt = _query_sources()
    if deleted:
        stmt = stmt.where(db.Source.deleted.is_(True))
    if disabled:
        stmt = stmt.where(db.Source.allow.is_(False))
    if archive == 'all':
        stmt = stmt.where(db.Source.archive_full.is_(True))
    elif archive == 'top':
        stmt = stmt.where(db.Source.archive_part.is_(True))
    elif archive == 'latest':
        stmt = stmt.where(db.Source.archive_latest.is_(True))
    elif archive == 'none':
        stmt = stmt.where(db.Source.archive_full.is_(False))
        stmt = stmt.where(db.Source.archive_part.is_(False))
        stmt = stmt.where(db.Source.archive_latest.is_(False))
    if shard:
        stmt = stmt.where(shard_clause(shard))
    return base.session.execute(stmt).scalars().all()


def find_due(base, url=None, force=False):
    """Return sources to process for fetch/sync. Filters in SQL when no URL given."""
    stmt = _query_source(base, url) if url else _query_sources_due(force)
    return base.session.execute(stmt).scalars().all()


def claim_due(base, shard, taken):
    """Take the next due source (of shard) and move its sync_next a day on, so another node of the
    shard passes it by and a failed run retries it tomorrow. Never-synced first. taken holds the
    ids this run already had. None if nothing is left."""
    s = db.Source
    stmt = _query_sources_due().where(s.id.not_in(taken))
    if shard:
        stmt = stmt.where(shard_clause(shard))
    source = base.session.scalars(stmt.order_by(s.sync_next.asc().nulls_first(), s.id)
                                  .limit(1).with_for_update(skip_locked=True)).first()
    if source:
        source.sync_next = datetime.now(timezone.utc) + timedelta(days=1)
        taken.add(source.id)
    base.session.commit()
    return source


def enable(base, url):
    return _toggle_source(base, url, True)


def disable(base, url):
    return _toggle_source(base, url, False)


def hide(base, url, channel_too=False):
    """Hide every video of the channel from the site, those other channels share included, stop its
    sync and exclude it from 'wayback sync', which would otherwise add visible videos to it. With
    channel_too, the channel is hidden as well. Returns the number of videos changed, or None if url
    isn't tracked. The site shows it after the next view refresh."""
    source = base.session.execute(_query_source(base, url)).scalars().first()
    if not source:
        return None
    source.allow = False
    source.wayback_next = datetime(2999, 1, 1, tzinfo=timezone.utc)    # 2999 is 'excluded'
    if channel_too:
        source.hidden = True
    return _set_videos_allow(base, source, False)


def unhide(base, url):
    """Undo hide: every video of the channel is shown, ones hidden one by one included, and the
    channel syncs again unless it is deleted. Returns as hide."""
    source = base.session.execute(_query_source(base, url)).scalars().first()
    if not source:
        return None
    source.allow = not source.deleted
    source.wayback_next = None
    source.hidden = False
    return _set_videos_allow(base, source, True)


def _set_videos_allow(base, source, allow):
    changed = [v for v in source.videos if v.allow != allow]
    for video in changed:
        video.allow = allow
    base.session.commit()
    return len(changed)


# --- query builders ---

def _query_sources():
    return select(db.Source).options(lazyload(db.Source.videos))


def _query_sources_due(force=False):
    stmt = (
        _query_sources()
        .where(db.Source.deleted.is_(False))
        .where(db.Source.allow.is_(True))
    )
    if not force:
        stmt = stmt.where(
            or_(
                db.Source.sync_next.is_(None),
                db.Source.sync_next <= datetime.now(timezone.utc),
            )
        )
    return stmt


def _query_source(base, url):
    if not url.startswith('http'):
        return _query_sources().where(db.Source.extractor_data == url)
    m = re.search(r'/channel/(UC[^/?#]+)|[?&]list=(PL[^&]+)', url)
    extractor_data = (m.group(1) or m.group(2)) if m else url
    return _query_sources().where(db.Source.extractor_data == extractor_data)


def _select_source(base, info):
    return (
        _query_sources()
        .where(db.Source.extractor_data == base.ytdl.get_data_from_info(info))
    )


# --- business logic ---

def _toggle_source(base, url, allow):
    srcs = base.session.execute(_query_source(base, url)).scalars().all()
    if not srcs:
        return False
    for source in srcs:
        source.allow = allow
    base.session.commit()
    return True


def update(base, source, force):
    """Fetch the source's listing and link new videos, as yt-syncac's sync_source.
    Returns True if the listing was stored. Doesn't move sync_next: sync.sync_source does that
    after the per-video metadata (as yt-syncac, whose fetch alone leaves next alone)."""
    if not source.allow or source.deleted:
        return False
    if not (force or source.sync_next is None or source.sync_next <= datetime.now(timezone.utc)):
        return False

    base.log(f'[ytsync] Updating {source.url}')

    # /channel/UCxxxx returns tabs as top-level entries in newer yt-dlp.
    # /channel/UCxxxx/videos fetches the Videos tab directly with full pagination.
    if source.extractor_data and source.extractor_data.startswith('UC'):
        primary_url = f'https://www.youtube.com/channel/{source.extractor_data}/videos'
    else:
        primary_url = source.url

    last_exc = None
    for attempt in range(6):
        try:
            info = base.ytdl.extract_info(primary_url, download=False)
            last_exc = None
            break
        except yt_dlp.DownloadError as e:
            last_exc = e
            if not ytdl.is_transient_source_error(e):
                base.warn(f'[ytsync] permanent error on attempt {attempt + 1}/6, skipping retries: {source.url}\n  {ytdl.strip_ansi(str(e))}')
                break
            if attempt < 5:
                base.warn(f'[ytsync] transient error on attempt {attempt + 1}/6, retrying in 10s: {source.url}\n  {ytdl.strip_ansi(str(e))}')
                time.sleep(10)
            else:
                base.warn(f'[ytsync] all 6 fetch attempts failed: {source.url}\n  {ytdl.strip_ansi(str(e))}')
        except Exception as e:
            base.warn(f'[ytsync] unexpected error fetching {source.url}: {type(e).__name__}: {e}')
            base.session.rollback()
            return False

    is_channel = bool(source.extractor_data and source.extractor_data.startswith('UC'))
    videos_tab_failed = False
    if last_exc is not None and ytdl.is_channel_exists_error(last_exc):
        if not is_channel:
            base.warn(f'[ytsync] playlist has no fetchable content, skipping: {source.url}')
            base.session.rollback()
            return False
        # the channel exists but has no /videos tab: collect the other tabs instead
        base.warn(f'[ytsync] /videos tab unavailable, trying other tabs: {source.url}')
        videos_tab_failed = True
        info = None
        last_exc = None

    if last_exc is not None:
        # the fetch failing isn't enough: YouTube itself must say the source is gone
        reason = confirm_deleted(base, source)
        if reason is None:
            base.session.rollback()
            return False
        mark_deleted(base, source, reason)
        return False

    all_entries = list(info.get('entries') or [info]) if info else []
    if is_channel:
        for tab in ('shorts', 'streams', 'podcasts', 'releases'):
            tab_url = f'https://www.youtube.com/channel/{source.extractor_data}/{tab}'
            try:
                tab_info = base.ytdl.extract_info(tab_url, download=False)
            except yt_dlp.DownloadError:
                continue
            tab_entries = tab_info.get('entries') or []
            if tab_entries:
                base.log(f'[ytsync]   {tab}: {len(tab_entries)} entries')
            all_entries.extend(tab_entries)
            # without /videos, take the channel metadata from the first tab that answered
            if info is None:
                info = tab_info

    if videos_tab_failed and not all_entries:
        if _has_no_public_videos(base, source):
            _mark_emptied(base, source)
            return False
        base.warn(f'[ytsync] no fetchable content on any tab, backing off 7 days: {source.url}')
        source.sync_next = datetime.now(timezone.utc) + timedelta(days=7)
        base.session.commit()
        return False

    try:
        raw_entries = all_entries
        if info:
            _apply_source_metadata(source, info)
        existing = {v.extractor_data: v for v in source.videos}
        added = 0
        total = 0
        for entry_info in raw_entries:
            try:
                entry_data = base.ytdl.get_data_from_info(entry_info)
            except (KeyError, TypeError):
                continue
            if len(entry_data) != 11:
                continue
            total += 1
            if entry_data in existing:
                # the listing's view count (rounded above 1K) keeps part's top-N ranking current
                # without a per-video fetch; enrich only fetches metadata for new videos
                video = existing[entry_data]
                video.view_count = _keep(entry_info.get('view_count'), video.view_count)
            else:
                base.log(f'[ytsync]   + {entry_data}')
                video = video_module._info_video(base, entry_info)
                source.videos.append(video)
                existing[entry_data] = video
                added += 1
        base.log(f'[ytsync] {source.url} — {total} from YT, {added} new')
        if total:
            source.emptied_date = None
        elif _has_no_public_videos(base, source):
            _mark_emptied(base, source)
            return False
        base.session.commit()
        return True
    except yt_dlp.DownloadError:
        base.session.rollback()
        return False


def _has_no_public_videos(base, source):
    """True if a channel ytac has videos of now has none, by the Data API's count. An empty listing
    alone isn't enough: a failing tab reads as empty. Without a key or an answer, False."""
    if not (base.yt_api_key and source.extractor_data.startswith('UC') and source.videos):
        return False
    try:
        item = ytapi.channel_batch([source.extractor_data], base.yt_api_key).get(source.extractor_data)
    except Exception as e:
        base.warn(f'[ytsync] Data API check failed, not marking emptied: {source.url}: {e}')
        return False
    return bool(item) and item.get('statistics', {}).get('videoCount') == '0'


def _mark_emptied(base, source):
    source.emptied_date = source.emptied_date or datetime.now(timezone.utc).date()
    source.sync_next = datetime.now(timezone.utc) + EMPTIED_RECHECK
    base.warn(f'[ytsync] no public videos since {source.emptied_date}, listing again in '
              f'{EMPTIED_RECHECK.days} days: {source.url}')
    base.session.commit()


def confirm_deleted(base, source):
    """YouTube's reason if the channel or playlist is really gone, else None.

    InnerTube browse must say gone 3 times, 5 s apart (innertube.browse_status), and, with a
    Data API key, the API must not return the channel either. Anything else, an unclear answer
    or an API error included, means it exists. Replaced the RSS 7×404 rule on 2026-10-29:
    YouTube's RSS feed now answers 404 or 500 for live channels as well.
    """
    reason = None
    for attempt in range(3):
        status, detail = innertube.browse_status(source.extractor_data)
        base.warn(f'[ytsync] deletion check {attempt + 1}/3 for {source.url}: {status} {detail!r}')
        if status != 'gone':
            return None
        reason = detail
        if attempt < 2:
            time.sleep(5)
    if base.yt_api_key and source.extractor_data.startswith('UC'):
        try:
            if ytapi.channel_batch([source.extractor_data], base.yt_api_key):
                base.warn(f'[ytsync] Data API still has the channel, not deleting: {source.url}')
                return None
        except Exception as e:
            base.warn(f'[ytsync] Data API check failed, not deleting: {source.url}: {e}')
            return None
    base.warn(f'[ytsync] confirmed gone: {source.url}: {reason}')
    return reason


def mark_deleted(base, source, reason, deleted_date=None):
    """Mark a source and its videos deleted, as yt-syncac's channel_deleted: the source is
    disabled and its archive levels cleared; videos without a deletion date get the source's
    (yt-syncac's videos_deleted), so they sort by it on the site. deleted_date defaults to today.
    The IA/AC refresh yt-syncac runs here is ytac-archive's maint deleted-sources, run for this
    source once the deletion is committed (refresh_deleted)."""
    deleted_date = deleted_date or datetime.now(timezone.utc).date()
    old_date = source.deleted_date if source.deleted else None   # set when the date is being corrected
    source.deleted = True
    source.deleted_date = deleted_date
    source.deleted_reason = reason or source.deleted_reason
    source.emptied_date = None
    # search Wayback again: what was still up last time is gone now. 2999 is 'excluded'
    if source.wayback_next and source.wayback_next.year < 2999:
        source.wayback_next = None
    source.allow = False
    source.archive_full = source.archive_part = source.archive_latest = False
    for video in source.videos:
        video.deleted = True
        if not video.deleted_date or video.deleted_date == old_date:
            video.deleted_date = deleted_date
    base.session.commit()
    refresh_deleted(base, source)


def refresh_deleted(base, source):
    """Run ytac-archive's IA/AC refresh (maint deleted-sources) for a source just marked deleted,
    so its videos show IA/AC thumbnails at once instead of after the nightly run. It waits for the
    refresh: a background process would be killed with the systemd unit when ytac exits. A failure
    only warns; the nightly maint deleted-sources picks the source up again. Skipped without
    ytac-archive installed."""
    exe = shutil.which('ytac-archive')
    if not exe:
        return
    cmd = [exe, 'maint', 'deleted-sources', '--source-id', str(source.id)]
    try:
        code = subprocess.run(cmd, stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        code = e
    if code != 0:
        base.warn(f'[ytsync] IA/AC refresh failed for deleted {source.url} ({code}); the nightly run retries')


def upload_channel_image(base, source):
    """Run ytac-archive's channel image upload (maint thumbs) for a channel just added, so the
    image name is set before the next view refresh (mv_channel) instead of only after the next
    02:00 maint run; a channel added between 02:00 and the 02:20 refresh otherwise showed the
    stand-in image for a day. maint thumbs takes every
    channel without an AC image, this one included. It waits, as refresh_deleted. A failure only
    warns; the nightly maint thumbs picks the channel up. Skipped without ytac-archive installed."""
    exe = shutil.which('ytac-archive')
    if not exe:
        return
    cmd = [exe, 'maint', 'thumbs']
    try:
        code = subprocess.run(cmd, stdin=subprocess.DEVNULL).returncode
    except OSError as e:
        code = e
    if code != 0:
        base.warn(f'[ytsync] channel image upload failed for {source.url} ({code}); the nightly run retries')


def mark_undeleted(base, source):
    """Undo mark_deleted, as yt-syncac's channel_undeleted, but only for the videos deleted with
    the source (no date, or on/after the source's): videos YouTube removed earlier stay deleted."""
    since = source.deleted_date
    for video in source.videos:
        if video.deleted and (not video.deleted_date or not since or video.deleted_date >= since):
            video.deleted = False
            video.deleted_date = None
            video.deleted_reason = None
    source.deleted = False
    source.deleted_date = None
    source.deleted_reason = None
    source.alive_last = None
    source.allow = True
    source.sync_next = None     # while deleted it queued ytac-archive's Wayback uploads
    base.session.commit()


def _prefer_channel_info(base, info):
    if info.get('id', '').startswith('UU'):
        channel_url = 'https://www.youtube.com/channel/UC' + info['id'][2:]
        base.log(f'[ytsync] Upgrading uploads playlist to channel {channel_url}')
        info = base.ytdl.extract_info(channel_url, download=False)
    if info.get('id', '').startswith('UC') and info.get('channel_url'):
        info['webpage_url'] = info['channel_url']
    return info


# --- pure data helpers ---

def _resize_yt_url(url, size):
    resized = re.sub(r'=s\d+', f'=s{size}', url)
    return resized if resized != url else url


def _best_thumbnail(info, max_size=250):
    thumbnails = info.get('thumbnails') or []
    square = [
        t for t in thumbnails
        if t.get('url') and t.get('width') and t.get('height')
        and t['width'] == t['height']
    ]
    if square:
        best = max(square, key=lambda t: t['width'])
        return _resize_yt_url(best['url'], max_size)
    candidates = [
        t for t in thumbnails
        if t.get('url') and t.get('width') and t.get('height')
        and t['width'] <= max_size and t['height'] <= max_size
    ]
    if candidates:
        return max(candidates, key=lambda t: t['width'] * t['height'])['url']
    if info.get('thumbnail'):
        return info['thumbnail']
    for t in reversed(thumbnails):
        if t.get('url'):
            return t['url']
    return None


def _keep(new, old):
    return new if new is not None else old


def _apply_source_metadata(source, info):
    """Apply yt-dlp source metadata. Fields yt-dlp omits keep their stored value (as yt-syncac).
    thumbnail_ytdlp isn't touched: it holds the AC object name of the channel image
    ('<UCid>.jpg'), which ytac-archive's maint thumbs uploads, as yt-syncac's ytc_thumbnail."""
    if info.get('id', '').startswith('UC'):
        title = info.get('channel') or info.get('uploader')
    else:
        title = info.get('title')
    source.title = title or source.title
    source.description = _keep(info.get('description'), source.description)
    source.tags = info.get('tags') or source.tags or []
    source.uploader_id = info.get('uploader_id') or source.uploader_id
    source.channel_follower_count = _keep(info.get('channel_follower_count'), source.channel_follower_count)
    source.view_count = _keep(info.get('view_count'), source.view_count)
    source.video_count = _keep(info.get('playlist_count'), source.video_count)


def _enrich_source(base, source):
    if not base.yt_api_key or not source.extractor_data.startswith('UC'):
        return
    today = datetime.now(timezone.utc).date()
    results = ytapi.channel_batch([source.extractor_data], base.yt_api_key)
    item = results.get(source.extractor_data)
    if item:
        ytapi.apply_channel_metadata(source, item)
    source.maint_yt_last = today


def _create_source(base, info, delta):
    source = db.Source(
        extractor_data=base.ytdl.get_data_from_info(info),
        url=info['webpage_url'],
        delta=delta,
        added_date=datetime.now(timezone.utc).date(),
    )
    base.session.add(source)
    return source
