from datetime import datetime, timezone

from sqlalchemy import or_, select

from ytac import db, sources, ytapi


def run(base, force=False, shard=None):
    check_channels_exist(base, shard=shard)
    enrich_channels(base, force=force, shard=shard)
    enrich_playlists(base, force=force)


def check_channels_exist(base, shard=None):
    """Ask the Data API about every channel not yet deleted, each run, ignoring the refresh schedule.

    A channel the API leaves out of its answer is checked with sync's rule
    (sources.confirm_deleted: InnerTube says gone, 3 times) and marked deleted if it holds. Sync
    only visits enabled channels when they are due, up to 45 days apart; this finds removals
    within a day and covers disabled channels too (in place of yt-syncac's checkdel_source). An
    API error raises before any check, so an outage can't delete channels. About 300 quota units
    for 15,000 channels. Playlists aren't covered: only sync detects a deleted playlist.
    """
    if not base.yt_api_key:
        return

    query = (
        select(db.Source.extractor_data)
        .where(db.Source.extractor_data.like('UC%'))
        .where(db.Source.deleted.is_(False))
    )
    if shard:
        query = query.where(sources.shard_clause(shard))
    channel_ids = base.session.execute(query).scalars().all()

    missing = []
    for i in range(0, len(channel_ids), 50):
        batch = channel_ids[i:i + 50]
        found = ytapi.channel_batch(batch, base.yt_api_key)
        missing.extend(channel_id for channel_id in batch if channel_id not in found)

    deleted = 0
    for channel_id in missing:
        source = base.session.execute(
            select(db.Source).where(db.Source.extractor_data == channel_id)
        ).scalar_one()
        reason = sources.confirm_deleted(base, source)
        if reason:
            sources.mark_deleted(base, source, reason)
            deleted += 1
    base.log(f'[maint:yt] Existence check: {len(channel_ids)} channel(s), '
             f'{len(missing)} missing from the Data API, {deleted} confirmed deleted')


def enrich_channels(base, force=False, shard=None):
    """Populate Source fields from YouTube Data API v3 for channels due a refresh."""
    if not base.yt_api_key:
        base.warn('[maint:yt] YTAC_YT_API_KEY not set, skipping')
        return

    today = datetime.now(timezone.utc).date()
    threshold = today - base.maint_check_interval

    query = (
        select(db.Source)
        .where(db.Source.extractor_data.like('UC%'))
        .where(db.Source.deleted.is_(False))
    )
    if shard:
        query = query.where(sources.shard_clause(shard))
    if not force:
        query = query.where(or_(
            db.Source.maint_yt_last.is_(None),
            db.Source.maint_yt_last < threshold,
        ))

    pending = base.session.execute(query).scalars().all()

    total = len(pending)
    if not total:
        base.log('[maint:yt] No channels need API enrichment')
        return

    for i in range(0, total, 50):
        batch = pending[i:i + 50]
        results = ytapi.channel_batch(
            [s.extractor_data for s in batch],
            base.yt_api_key,
        )
        for source in batch:
            item = results.get(source.extractor_data)
            if item:
                ytapi.apply_channel_metadata(source, item)
            source.maint_yt_last = today
        base.session.commit()
        base.log(f'[maint:yt] Enriched channels {min(i + 50, total)}/{total}')


def enrich_playlists(base, force=False):
    """Populate Source fields from YouTube Data API v3 for playlists due a refresh."""
    if not base.yt_api_key:
        return

    today = datetime.now(timezone.utc).date()
    threshold = today - base.maint_check_interval

    query = (
        select(db.Source)
        .where(~db.Source.extractor_data.like('UC%'))
    )
    if not force:
        query = query.where(or_(
            db.Source.maint_yt_last.is_(None),
            db.Source.maint_yt_last < threshold,
        ))

    pending = base.session.execute(query).scalars().all()

    total = len(pending)
    if not total:
        base.log('[maint:yt] No playlists need API enrichment')
        return

    for i in range(0, total, 50):
        batch = pending[i:i + 50]
        results = ytapi.playlist_batch(
            [s.extractor_data for s in batch],
            base.yt_api_key,
        )
        for source in batch:
            item = results.get(source.extractor_data)
            if item:
                ytapi.apply_playlist_metadata(source, item)
            source.maint_yt_last = today
        base.session.commit()
        base.log(f'[maint:yt] Enriched playlists {min(i + 50, total)}/{total}')
