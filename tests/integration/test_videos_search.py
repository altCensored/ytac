from datetime import datetime, timedelta, timezone

from sqlalchemy import String, Text, cast, column, func, or_, select, text, values

from ytac import db, videos
from ytac.db import Video


def _video(vid, **kw):
    fields = dict(
        title='news about cats', view_count=100, duration=600, filesize_approx=50,
        added_date=datetime.now(timezone.utc).date(),
    )
    fields.update(kw)
    return Video(extractor_data=vid, **fields)


def _ids(base, **kw):
    return {v.extractor_data for v in videos.search(base, 'cats', **kw)}


class TestSearchFilters:
    """Boundaries as yt-syncac's find: views > min, duration < max, size < max, added >= cutoff day."""

    def test_boundaries_are_strict(self, base):
        s = base.session
        s.add_all([
            _video('views000003', view_count=3), _video('views000004', view_count=4),
            _video('dur00007200', duration=7200), _video('dur00007199', duration=7199),
            _video('size0000100', filesize_approx=100), _video('size0000099', filesize_approx=99),
        ])
        s.flush()
        assert _ids(base, min_views=3, max_duration=7200, max_size=100) == {
            'views000004', 'dur00007199', 'size0000099',
        }

    def test_days_includes_cutoff_day(self, base):
        today = datetime.now(timezone.utc).date()
        s = base.session
        s.add_all([
            _video('day00000020', added_date=today - timedelta(days=20)),
            _video('day00000021', added_date=today - timedelta(days=21)),
        ])
        s.flush()
        assert _ids(base, days=20) == {'day00000020'}

    def test_found_excluded_unless_included(self, base):
        s = base.session
        s.add_all([_video('found000001', found=True), _video('notfound001')])
        s.flush()
        assert _ids(base) == {'notfound001'}
        assert _ids(base, include_found=True) == {'found000001', 'notfound001'}

    def test_excludes_deleted_disallowed_and_archived(self, base):
        s = base.session
        s.add_all([
            _video('deleted0001', deleted=True), _video('disallowed1', allow=False),
            _video('onia0000001', ia_exists=True), _video('onac0000001', ac_exists=True),
            _video('nomatch0001', title='dogs'), _video('match000001'),
        ])
        s.flush()
        assert _ids(base) == {'match000001'}
        assert _ids(base, include_archived=True) == {'match000001', 'onia0000001', 'onac0000001'}


class TestSearchTerms:
    """search_terms is the one-pass form of looping search over terms."""

    def _pairs(self, base, terms, **kw):
        return [(v.extractor_data, term) for v, term in videos.search_terms(base, terms, **kw)]

    def test_each_video_once_with_first_alphabetical_term(self, base):
        s = base.session
        s.add_all([
            _video('both0000001', title='cats and dogs'),
            _video('dogs0000001', title='dogs'),
            _video('cats0000001', title='cats'),
            _video('none0000001', title='birds'),
        ])
        s.flush()
        assert self._pairs(base, ['dogs', 'cats']) == [
            ('both0000001', 'cats'), ('cats0000001', 'cats'), ('dogs0000001', 'dogs'),
        ]

    def test_matches_description_and_tags(self, base):
        s = base.session
        s.add_all([
            _video('desc0000001', title='x', description='about CATS'),
            _video('tags0000001', title='x', tags=['cats']),
            _video('miss0000001', title='x'),
        ])
        s.flush()
        assert {i for i, _ in self._pairs(base, ['cats'])} == {'desc0000001', 'tags0000001'}

    def test_wildcards_in_term_as_search(self, base):
        s = base.session
        s.add_all([_video('wild0000001', title='cat food'), _video('wild0000002', title='dog food')])
        s.flush()
        assert {i for i, _ in self._pairs(base, ['c%d'])} == {'wild0000001'}
        assert {v.extractor_data for v in videos.search(base, 'c%d')} == {'wild0000001'}

    def test_same_videos_as_looping_search(self, base):
        s = base.session
        today = datetime.now(timezone.utc).date()
        s.add_all([
            _video('eq000000001', title='cats'), _video('eq000000002', title='dogs'),
            _video('eq000000003', title='cats dogs'), _video('eq000000004', title='cats', found=True),
            _video('eq000000005', title='dogs', added_date=today - timedelta(days=30)),
            _video('eq000000006', title='cats', ia_exists=True), _video('eq000000007', title='birds'),
        ])
        s.flush()
        for kw in ({}, {'days': 20}, {'include_found': True}, {'include_archived': True}):
            looped = {v.extractor_data for t in ('cats', 'dogs') for v in videos.search(base, t, **kw)}
            assert {i for i, _ in self._pairs(base, ['cats', 'dogs'], **kw)} == looped

    def test_limit_is_total(self, base):
        s = base.session
        s.add_all([_video(f'lim0000000{i}', title='cats') for i in range(5)] + [_video('lim0000000d', title='dogs')])
        s.flush()
        assert len(self._pairs(base, ['cats', 'dogs'], limit=3)) == 3
        # ordered by term then id, so the cut falls on dogs last
        assert [t for _, t in self._pairs(base, ['cats', 'dogs'], limit=6)][-1] == 'dogs'

    def test_no_terms(self, base):
        assert videos.search_terms(base, []) == []


class TestSearchShards:
    """The five shards partition the search: pairwise disjoint, together the unsharded result."""

    # last characters: two per group, plus two outside the 16 (odd IDs) for 'other'
    IDS = ['aaaaaaaaaaA', 'aaaaaaaaaaE', 'aaaaaaaaaaQ', 'aaaaaaaaaac', 'aaaaaaaaaag', 'aaaaaaaaaas',
           'aaaaaaaaaaw', 'aaaaaaaaaa8', 'aaaaaaaaaaB', 'aaaaaaaaaa-']

    def _seed(self, base):
        base.session.add_all([_video(i, title='cats') for i in self.IDS])
        base.session.flush()

    def test_shards_partition_the_unsharded_result(self, base):
        from ytac.sources import SHARD_OTHER
        self._seed(base)
        shards = ['A', 'Q', 'g', 'w', SHARD_OTHER]
        got = {s: {v.extractor_data for v, _ in videos.search_terms(base, ['cats'], shard=s)} for s in shards}
        assert got['A'] == {'aaaaaaaaaaA', 'aaaaaaaaaaE'}
        assert got['Q'] == {'aaaaaaaaaaQ', 'aaaaaaaaaac'}
        assert got['g'] == {'aaaaaaaaaag', 'aaaaaaaaaas'}
        assert got['w'] == {'aaaaaaaaaaw', 'aaaaaaaaaa8'}
        assert got[SHARD_OTHER] == {'aaaaaaaaaaB', 'aaaaaaaaaa-'}
        everything = {v.extractor_data for v, _ in videos.search_terms(base, ['cats'])}
        assert set().union(*got.values()) == everything and sum(len(x) for x in got.values()) == len(everything)

    def test_search_takes_a_shard_too(self, base):
        self._seed(base)
        assert {v.extractor_data for v in videos.search(base, 'cats', shard='A')} == {'aaaaaaaaaaA', 'aaaaaaaaaaE'}


def _old_search_terms(base, terms, limit=None, shard=None, **kw):
    """search_terms before the LATERAL rewrite (2026-11-25), as the reference for its results."""
    t = values(column('term', String), name='t').data([(x,) for x in terms])
    pattern = func.concat('%', t.c.term, '%')
    first = func.min(t.c.term)
    stmt = (
        select(Video, first)
        .join(t, or_(Video.title.ilike(pattern), Video.description.ilike(pattern),
                     cast(Video.tags, Text).ilike(pattern)))
        .where(Video.deleted.is_(False)).where(Video.allow.is_(True))
        .group_by(Video.id).order_by(first, Video.id)
    )
    stmt = videos._search_filters(stmt, kw.get('days'), kw.get('min_views', 3), kw.get('max_duration', 7200),
                                  kw.get('max_size', 4027000000), kw.get('include_archived', False),
                                  kw.get('include_found', False), shard)
    if limit:
        stmt = stmt.limit(limit)
    return [(v.extractor_data, term) for v, term in base.session.execute(stmt).all()]


class TestSearchTermsMatchesTheOldQuery:
    """Both forms (with and without days) return the same pairs, in the same order, as the old pooled join."""

    def test_same_pairs_and_order(self, base):
        today = datetime.now(timezone.utc).date()
        s = base.session
        s.add_all([
            _video('aaaaaaaaaaA', title='Cats and DOGS'),
            _video('aaaaaaaaaaE', title='x', description='all about cats'),
            _video('aaaaaaaaaaQ', title='x', tags=['dogs', 'pets']),
            _video('aaaaaaaaaac', title='cat food'),
            _video('aaaaaaaaaag', title='dogs', found=True),
            _video('aaaaaaaaaas', title='cats', added_date=today - timedelta(days=30)),
            _video('aaaaaaaaaaw', title='cats', ia_exists=True),
            _video('aaaaaaaaaa8', title='birds'),
            _video('aaaaaaaaaa-', title='dogs', deleted=True),
        ])
        s.flush()
        terms = ['dogs', 'cats', 'c%d', 'pet_']
        for kw in ({}, {'limit': 2}, {'limit': 4}, {'shard': 'A'}, {'days': 20},
                   {'days': 40}, {'days': 20, 'limit': 2}, {'days': 20, 'shard': 'A'}, {'days': 20, 'include_found': True},
                   {'include_found': True}, {'include_archived': True}):
            new = [(v.extractor_data, term) for v, term in videos.search_terms(base, terms, **kw)]
            assert new == _old_search_terms(base, terms, **kw), kw


class TestTrigramIndexes:
    """The term searches use the trigram indexes, not a scan of every video."""

    NAMES = ('ix_video_title_trgm', 'ix_video_description_trgm', 'ix_video_tags_trgm')

    def _plan(self, base, stmt):
        from sqlalchemy.dialects import postgresql
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
        base.session.execute(text('SET LOCAL enable_seqscan = off'))   # a tiny table would hide the index
        return '\n'.join(r[0] for r in base.session.execute(text(f'EXPLAIN {sql}')))

    def test_term_match_uses_all_three_indexes(self, base):
        plan = self._plan(base, select(Video.id).where(videos._term_match('%cats%')))
        for name in self.NAMES:
            assert name in plan, plan

    def test_video_id_matches_whole_and_exact(self, base):
        base.session.add(_video('XqbAI4flDJI', title='dogs', added_date=datetime.now(timezone.utc).date()))
        base.session.flush()
        for kw in ({}, {'days': 20}):
            assert [v.extractor_data for v in videos.search(base, 'XqbAI4flDJI', **kw)] == ['XqbAI4flDJI']
            assert len(videos.search_terms(base, ['XqbAI4flDJI'], **kw)) == 1
        for term in ('XqbAI4', 'xqbai4fldji'):
            assert videos.search(base, term) == []

    def test_typed_words_match_anywhere_saved_terms_stay_phrases(self, base):
        base.session.add_all([_video('allwords001', title='Tucker on it', description='Carlson, the Talmud'),
                              _video('twowords001', title='Tucker Carlson')])
        base.session.flush()
        assert [v.extractor_data for v in videos.search(base, 'talmud tucker  carlson')] == ['allwords001']
        assert videos.search_terms(base, ['tucker talmud']) == []

    def test_search_terms_looks_up_each_term_in_the_indexes(self, base):
        from unittest.mock import MagicMock
        recorder = MagicMock()
        videos.search_terms(recorder, ['cats', 'dogs'], shard='A', limit=5)
        stmt = recorder.session.execute.call_args_list[-1].args[0]
        plan = self._plan(base, stmt)
        for name in self.NAMES:
            assert name in plan, plan
