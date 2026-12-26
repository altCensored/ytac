import urllib.error

from datetime import datetime

from sqlalchemy import select, update

from ytac import db, ytapi


def run(base, limit=None):
    """Fill the empty upload date of live videos from the YouTube Data API (50 videos per quota
    unit). Videos the API doesn't list (private, deleted) stay empty. A refused request (quota,
    key) stops the run; what was filled stays, so the next run carries on."""
    if not base.yt_api_key:
        base.warn('[maint:dates] YTAC_YT_API_KEY not set, skipping')
        return

    stmt = (
        select(db.Video.id, db.Video.extractor_data)
        .where(db.Video.deleted.is_(False), db.Video.published.is_(None))
        .limit(limit)
    )
    videos = base.session.execute(stmt).all()
    base.log(f'[maint:dates] {len(videos)} live videos without a date')

    filled = failed = 0
    for i in range(0, len(videos), 50):
        batch = videos[i:i + 50]
        try:
            items = ytapi.video_batch([v.extractor_data for v in batch], base.yt_api_key)
        except urllib.error.HTTPError as e:
            if e.code < 500:
                base.warn(f'[maint:dates] Data API refused the request, stopping at {i}: {e}')
                break
            base.warn(f'[maint:dates] Data API batch failed at offset {i}: {e}')
            failed += len(batch)
            continue
        except Exception as e:
            base.warn(f'[maint:dates] Data API batch failed at offset {i}: {e}')
            failed += len(batch)
            continue
        rows = []
        for video in batch:
            published = items.get(video.extractor_data, {}).get('snippet', {}).get('publishedAt')
            if published:
                day = datetime.fromisoformat(published.replace('Z', '+00:00')).date()
                rows.append({'id': video.id, 'published': day})
        if rows:
            base.session.execute(update(db.Video), rows)
            base.session.commit()
            filled += len(rows)
        if i % 10000 == 0:
            base.log(f'[maint:dates] {i + len(batch)}/{len(videos)}, filled {filled}')

    base.log(f'[maint:dates] complete — filled {filled}, failed {failed}, of {len(videos)}')
