"""Shared proxy pool (YTAC_PROXY_POOL).

A job's proxy is, in order: --proxy, its own YTAC_<JOB>_PROXY (pinned), then a pick from the pool.
Uploads pick the proxy with the fewest bytes this billing cycle (from upload_attempt); metadata
jobs move almost no bytes and pick at random.
"""
import random
from datetime import datetime, timezone

from sqlalchemy import func, select

from ytac import config, db


# Attempts that moved video bytes through the proxy. Skips and aborts download nothing; a yt_fail
# is a refused or failed download, too small to count. A transient failure may have failed before
# or during the download, so it is counted (a slight overcount is the safe side).
DOWNLOAD_OUTCOMES = ('success', 'ia_fail', 'transient')


def key(url):
    """The form upload_attempt.actual_proxy stores: credentials masked."""
    from ytac.attempts import redact  # attempts imports ytdl, which imports this module
    return redact(url)


def cycle_start(now, day):
    """Start (UTC midnight) of the billing cycle containing now, when cycles begin on `day` of the month."""
    day = min(max(day, 1), 28)
    year, month = now.year, now.month
    if now.day < day:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return datetime(year, month, day, tzinfo=timezone.utc)


def usage(session, since):
    """Bytes and attempts per masked proxy URL since `since`, for attempts that downloaded
    (DOWNLOAD_OUTCOMES) only."""
    rows = session.execute(
        select(db.UploadAttempt.actual_proxy, func.coalesce(func.sum(db.UploadAttempt.video_filesize), 0),
               func.count())
        .where(db.UploadAttempt.actual_proxy.is_not(None), db.UploadAttempt.started_at >= since,
               db.UploadAttempt.outcome.in_(DOWNLOAD_OUTCOMES))
        .group_by(db.UploadAttempt.actual_proxy))
    return {proxy: (int(size), count) for proxy, size, count in rows}


def choose(session=None, now=None):
    """A proxy URL from the pool, or None when no pool is set. With a session: least bytes this
    cycle (ties at random); a failed query falls back to a random pick."""
    pool = config.PROXY_POOL
    if not pool:
        return None
    if session is not None:
        try:
            used = usage(session, cycle_start(now or datetime.now(timezone.utc), config.PROXY_CYCLE_DAY))
            fewest = min(used.get(key(url), (0, 0))[0] for url in pool)
            pool = [url for url in pool if used.get(key(url), (0, 0))[0] == fewest]
        except Exception:
            session.rollback()
    return random.choice(pool)
