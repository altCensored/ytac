from unittest.mock import MagicMock, patch

import pytest

from ytac import sources, sync
from tests.conftest import make_source


class TestForEachSource:
    def test_failure_does_not_stop_batch_and_raises_after(self):
        base = MagicMock()
        a, b, c = (make_source(url=f'https://y/{n}') for n in 'abc')
        seen = []

        def body(source):
            seen.append(source.url)
            if source is b:
                raise ValueError('boom')

        with pytest.raises(sync.SourceBatchError) as err:
            sync.for_each_source(base, [a, b, c], body, 'fetch')
        assert seen == ['https://y/a', 'https://y/b', 'https://y/c']
        assert err.value.failed == ['https://y/b']
        base.session.rollback.assert_called_once()

    def test_fatal_exception_ends_batch(self):
        class Outage(Exception):
            pass

        def body(source):
            raise Outage()

        with pytest.raises(Outage):
            sync.for_each_source(MagicMock(), [make_source(), make_source()], body, 'upload', fatal=(Outage,))

    def test_no_failure_no_error(self):
        sync.for_each_source(MagicMock(), [make_source()], lambda s: None, 'fetch')


class TestShard:
    def test_fetch_filters_shard(self):
        base = MagicMock()
        keep = make_source(extractor_data='UCxxxxA')
        skip = make_source(extractor_data='UCxxxxQ')
        with (
            patch('ytac.sync.sources.find_due', return_value=[keep, skip]),
            patch('ytac.sync.sources.update') as update,
        ):
            sync.fetch(base, shard='A')
        update.assert_called_once_with(base, keep, False)

    def test_other_takes_the_ids_no_letter_shard_covers(self):
        base = MagicMock()
        channel = make_source(extractor_data='UCxxxxA')
        playlist = make_source(extractor_data='PLxxxxk')
        with (
            patch('ytac.sync.sources.find_due', return_value=[channel, playlist]),
            patch('ytac.sync.sources.update') as update,
        ):
            sync.fetch(base, shard='other')
        update.assert_called_once_with(base, playlist, False)

    def test_letter_shards_skip_playlists_ending_elsewhere(self):
        playlist = make_source(extractor_data='PLxxxxk')
        assert not any(sources.in_shard(playlist, s) for s in sources.SHARDS)
        assert sources.in_shard(playlist, None)


class TestSyncSource:
    def _run(self, stored):
        base = MagicMock()
        source = make_source()
        source.sync_next = None
        from datetime import timedelta
        source.delta = timedelta(days=5)
        with (
            patch('ytac.sync.sources.update', return_value=stored) as update,
            patch('ytac.sync.videos.enrich') as enrich,
        ):
            sync.sync_source(base, source, force=True)
        return source, update, enrich

    def test_fetch_enrich_then_schedule(self):
        from datetime import datetime, timedelta, timezone
        source, update, enrich = self._run(True)
        update.assert_called_once()
        enrich.assert_called_once()
        assert timedelta(days=4, hours=23) < source.sync_next - datetime.now(timezone.utc) <= timedelta(days=5)

    def test_nothing_stored_no_enrich_no_schedule(self):
        source, update, enrich = self._run(False)
        enrich.assert_not_called()
        assert source.sync_next is None

    def test_fetch_does_not_enrich(self):
        base = MagicMock()
        with (
            patch('ytac.sync.sources.find_due', return_value=[make_source()]),
            patch('ytac.sync.sources.update') as update,
            patch('ytac.sync.videos.enrich') as enrich,
        ):
            sync.fetch(base)
        update.assert_called_once()
        enrich.assert_not_called()
