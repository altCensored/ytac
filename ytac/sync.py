import traceback
from datetime import datetime, timezone

from ytac import migrate, sources, videos, views


class SourceBatchError(RuntimeError):
    """Some sources failed in a batch; the others were processed."""

    def __init__(self, label, failed):
        self.failed = failed
        super().__init__(f'{label}: {len(failed)} source(s) failed: {", ".join(failed)}')


def for_each_source(base, items, body, label, fatal=()):
    """Run body(source) for each source; one failing source doesn't stop the batch.

    The failure is logged with its traceback and the session rolled back. After the loop,
    SourceBatchError is raised so the command still exits non-zero (as in yt-syncac).
    Exceptions in fatal (e.g. an IA outage) are not caught: they end the whole batch.
    """
    failed = []
    for source in items:
        url = source.url
        try:
            body(source)
        except fatal:
            raise
        except Exception:
            base.warn(f'[{label}] source failed, continuing with next: {url}\n{traceback.format_exc()}')
            base.session.rollback()
            failed.append(url)
    if failed:
        raise SourceBatchError(label, failed)


def init(base):
    migrate.run(base)


def sync_source(base, source, force=False):
    """One source's sync, as yt-syncac's sync_source(sync=True): fetch the listing, fetch
    metadata for its new videos, then schedule the next sync. ytac-archive's upload runs this
    first too, as yt-syncac's upload does."""
    if not sources.update(base, source, force):
        return
    videos.enrich(base, source)
    source.sync_next = datetime.now(timezone.utc) + source.delta
    base.session.commit()


def fetch(base, url=None, force=False, shard=None):
    """Fetch listings only; sync_next stays, as yt-syncac's fetch."""
    due = [s for s in sources.find_due(base, url, force) if sources.in_shard(s, shard)]
    for_each_source(base, due, lambda source: sources.update(base, source, force), 'fetch')


def sync(base, url=None, force=False, shard=None):
    """Sync the due sources, claimed one at a time so a shard can run on several nodes.
    A url or force takes its list up front and claims nothing."""
    if url or force:
        due = [s for s in sources.find_due(base, url, force) if sources.in_shard(s, shard)]
    else:
        taken = set()
        due = iter(lambda: sources.claim_due(base, shard, taken), None)
        force = True        # the claim moved sync_next on; update() still skips disabled and deleted
    for_each_source(base, due, lambda source: sync_source(base, source, force), 'sync')


def refresh(base):
    views.refresh_all(base.session)
