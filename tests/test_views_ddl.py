import re

from ytac import views


def _statements(ix_sql):
    return ix_sql if isinstance(ix_sql, list) else [ix_sql]


def test_no_view_has_a_document_column_any_more():
    # altcensored switched to BM25 on 2026-11-25 and dropped its tsvector search
    for name, mv_sql, ix_sql in views._VIEWS:
        assert 'AS document' not in mv_sql, name
        assert not any('document' in stmt for stmt in _statements(ix_sql)), name


def test_every_index_statement_is_on_its_own_view():
    """create_all renames each index statement to build on <view>__next; it must name its own view."""
    for name, _, ix_sql in views._VIEWS:
        for stmt in views._index_statements(name, ix_sql, bm25=True):
            m = views._INDEX.search(stmt)
            assert m and m.group(4) == name, stmt


def test_index_names_are_unique_and_prefixed():
    names = []
    for _, _, ix_sql in views._VIEWS:
        for stmt in _statements(ix_sql):
            names.append(re.search(r'INDEX (\w+) ON', stmt).group(1))
    assert len(names) == len(set(names))
    assert all(n.startswith('ix_mv_') for n in names)


def _normalized(sql):
    return ' '.join(sql.split())


def test_bm25_indexes_cover_the_four_searchable_views():
    assert set(views._BM25) == {'mv_video', 'mv_channel', 'mv_playlist', 'mv_altcen_user'}
    for name, stmt in views._BM25.items():
        assert re.match(rf'CREATE INDEX ix_{name}_bm25 ON {name} USING paradedb \(\s*id,', stmt), name


def test_the_production_bm25_script_matches_the_views():
    """scripts/build_bm25_indexes.sql adds the same indexes to a live database, concurrently."""
    from pathlib import Path
    script = _normalized((Path(__file__).parents[1] / 'scripts' / 'build_bm25_indexes.sql').read_text())
    for stmt in views._BM25.values():
        expected = _normalized(stmt).replace('CREATE INDEX ', 'CREATE INDEX CONCURRENTLY IF NOT EXISTS ', 1) + ';'
        assert expected in script
    assert script.count('USING paradedb') == len(views._BM25)


def test_search_words_reads_mv_video_schema_qualified_and_comes_last():
    """ts_stat runs its query string with search_path = pg_catalog, pg_temp (PG 17+ CREATE/REFRESH
    MATERIALIZED VIEW), so an unqualified mv_video fails; refresh_all must reach it after mv_video."""
    sql = dict((n, s) for n, s, _ in views._VIEWS)['mv_search_words']
    assert 'FROM public.mv_video$$' in sql
    assert "COALESCE(source_title, '')" in sql
    assert "AND word NOT IN ('spotnik')" in sql
    assert views._NAMES[-1] == 'mv_search_words'
    assert views._AFTER_SWAP == {'mv_search_words'}
