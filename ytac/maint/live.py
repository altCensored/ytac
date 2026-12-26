from sqlalchemy import select

from ytac import db, sources, videos, ytapi


_LIVE_PENDING = ('is_live', 'is_upcoming', 'post_live')
# ended streams and premieres that turned out not to be live: fetch their metadata again
_RESYNC = frozenset(('was_live', 'not_live'))


def _candidates(base, url, shard, limit):
    stmt = (
        select(db.Video)
        .where(db.Video.deleted.is_(False))
        .where(db.Video.live_status.in_(_LIVE_PENDING))
    )
    if url:
        found = sources.find(base, url)
        if not found:
            base.warn(f'[maint:live] source not found for {url}')
            return None
        stmt = stmt.where(db.Video.id.in_(
            select(db.content_table.c.video_id).where(db.content_table.c.source_id == found[0].id)
        ))
    if shard:
        stmt = stmt.where(db.Video.id.in_(
            select(db.content_table.c.video_id)
            .join(db.Source, db.Source.id == db.content_table.c.source_id)
            .where(sources.shard_clause(shard))
        ))
    # no ORDER BY, as yt-syncac: rechecked videos change status and leave the set
    return base.session.scalars(stmt.limit(limit)).all()


def run(base, url=None, shard=None, limit=5000):
    """Refresh live_status of live, upcoming and post-live videos from the YouTube Data API, as
    yt-syncac's checklive. Videos that became was_live or not_live get their metadata fetched
    again (videos.refresh), so the next upload sees their real duration and size."""
    if not base.yt_api_key:
        base.warn('[maint:live] YTAC_YT_API_KEY not set, skipping')
        return

    candidates = _candidates(base, url, shard, limit)
    if candidates is None:
        return
    if len(candidates) == limit:
        base.warn(f'[maint:live] candidate list hit limit={limit}; some live videos may be skipped')
    base.log(f'[maint:live] {len(candidates)} candidates (shard={shard})')

    statuses = {}
    ids = [v.extractor_data for v in candidates]
    for i in range(0, len(ids), 50):
        try:
            items = ytapi.video_batch(ids[i:i + 50], base.yt_api_key)
        except Exception as e:
            # a failed batch is skipped, not fatal (as yt-syncac)
            base.warn(f'[maint:live] Data API batch failed at offset {i}: {e}')
            continue
        statuses.update({vid: ytapi.live_status(item) for vid, item in items.items()})

    promoted = now_vod = still_pending = unchanged = missing = 0
    to_resync = []
    for video in candidates:
        new = statuses.get(video.extractor_data)
        if new is None:
            missing += 1  # not in the Data API (deleted, private): maint deleted handles it
            continue
        if new == video.live_status:
            unchanged += 1
            continue
        video.live_status = new
        if new == 'was_live':
            promoted += 1
        elif new == 'not_live':
            now_vod += 1
        else:
            still_pending += 1
        if new in _RESYNC:
            to_resync.append(video)
    base.session.commit()

    for video in to_resync:
        videos.refresh(base, video)

    base.log(
        f'[maint:live] complete — scanned {len(candidates)}, promoted(was_live) {promoted}, '
        f'now_vod {now_vod}, still_pending {still_pending}, unchanged {unchanged}, '
        f'missing {missing}, re-synced {len(to_resync)}'
    )
