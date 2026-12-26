import pytest
from sqlalchemy.orm import Session, configure_mappers

from ytac.db import AltcenUser, MvPlaylist, MvVideo


class TestMvWriteGuard:
    def test_flush_of_new_mv_row_is_blocked(self):
        session = Session()
        session.add(MvVideo(id=1, extractor_data='dQw4w9WgXcQ'))
        with pytest.raises(RuntimeError, match="'mv_video'"):
            session.flush()


class TestMvPlaylistUser:
    def test_user_relationship_targets_altcen_user(self):
        configure_mappers()
        rel = MvPlaylist.__mapper__.relationships['user']
        assert rel.mapper.class_ is AltcenUser
        assert rel.viewonly
