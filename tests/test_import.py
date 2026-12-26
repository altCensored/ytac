from datetime import datetime, timezone

import pytest

psycopg2 = pytest.importorskip('psycopg2')  # import_from_altcen needs ytac[import]

import import_from_altcen as imp


def _row(id, **kwargs):
    row = dict.fromkeys(imp._IA_FIELDS + imp._AC_FIELDS, None)
    row.update(dict.fromkeys(('ia_exists', 'ia_novideo', 'ia_restricted', 'ia_loggedin',
                              'ia_uploadother', 'ia_dark', 'ac_exists', 'ac_exists_mkv',
                              'limited', 'found', 'deleted'), False))
    row.update(id=id, extractor_data='9jzs7y_MIJs', title=f'title {id}')
    row.update(kwargs)
    return row


def test_merge_keeps_newest_row():
    merged, dropped = imp.merge_videos([_row(5, deleted=False), _row(2, deleted=True)])
    assert merged['id'] == 5
    assert merged['title'] == 'title 5'
    assert merged['deleted'] is False
    assert dropped == [2]


def test_merge_takes_ia_fields_from_row_on_ia():
    # the production case: an old row on IA, a newer one without IA state
    old = _row(2557979, ia_exists=True, ia_novideo=False, ia_uploadother=True)
    new = _row(4841690)
    merged, dropped = imp.merge_videos([old, new])
    assert merged['id'] == 4841690
    assert merged['ia_exists'] is True
    assert merged['ia_uploadother'] is True
    assert dropped == [2557979]


def test_merge_takes_ac_fields_from_row_on_ac():
    old = _row(1, ac_exists=True, thumbnail_ac='x.webp', ac_exists_mkv=True)
    merged, _ = imp.merge_videos([old, _row(2)])
    assert (merged['ac_exists'], merged['thumbnail_ac'], merged['ac_exists_mkv']) == (True, 'x.webp', True)


def test_merge_keeps_newest_ia_state_when_both_on_ia():
    merged, _ = imp.merge_videos([_row(1, ia_exists=True, ia_novideo=True),
                                  _row(2, ia_exists=True, ia_novideo=False)])
    assert merged['ia_novideo'] is False


def test_merge_ors_limited_and_found():
    merged, _ = imp.merge_videos([_row(1, limited=True), _row(2, found=True)])
    assert merged['limited'] is True
    assert merged['found'] is True


def test_merge_three_rows_drops_two():
    _, dropped = imp.merge_videos([_row(3), _row(1), _row(2)])
    assert dropped == [1, 2]


def test_sync_next_keeps_schedule_as_utc():
    assert imp._sync_next(datetime(2026, 11, 3, 6, 30)) == datetime(2026, 11, 3, 6, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize('ts', [None, datetime(1, 1, 1)])
def test_sync_next_sentinel_is_due_now(ts):
    assert imp._sync_next(ts) is None
