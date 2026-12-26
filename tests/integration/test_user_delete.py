"""Deleting a user deletes their playlists.

altcen's playlist.user_id foreign key is ON DELETE CASCADE. ytac's first schema lost that rule and
the model had no delete cascade, so deleting a user who owned a playlist made the ORM set the NOT NULL
user_id to NULL and PostgreSQL refused (a 500 on the app's /auth/delete; altcensored's handover,
2026-10-31). Everything runs in the session fixture's rolled-back transaction.
"""
from sqlalchemy import select, text

from ytac.db import AltcenUser, Playlist


def _user(session, n):
    user = AltcenUser(email=f'u{n}@example.invalid', username=f'user{n}')
    session.add(user)
    session.flush()
    return user


def _playlists(session, *hashids):
    return sorted(session.scalars(select(Playlist.hashid).where(Playlist.hashid.in_(hashids))).all())


def test_deleting_a_user_deletes_the_playlists_the_orm_has_loaded(session):
    user, other = _user(session, 1), _user(session, 2)
    user.playlists.extend([Playlist(hashid='mine1'), Playlist(hashid='mine2')])
    other.playlists.append(Playlist(hashid='theirs'))
    session.flush()

    session.delete(user)
    session.flush()

    assert _playlists(session, 'mine1', 'mine2', 'theirs') == ['theirs']


def test_deleting_a_user_whose_playlists_are_not_loaded_leaves_it_to_the_database(session):
    user = _user(session, 1)
    session.add_all([Playlist(hashid='mine1', user_id=user.id), Playlist(hashid='mine2', user_id=user.id)])
    session.flush()
    session.expire_all()                       # nothing loaded: passive_deletes lets the DB cascade

    session.delete(session.get(AltcenUser, user.id))
    session.flush()

    assert _playlists(session, 'mine1', 'mine2') == []


def test_the_database_cascades_without_the_orm(session):
    user = _user(session, 1)
    session.add(Playlist(hashid='mine1', user_id=user.id))
    session.flush()

    session.execute(text('DELETE FROM altcen_user WHERE id = :id'), {'id': user.id})

    assert _playlists(session, 'mine1') == []


def test_a_playlist_can_still_be_created_with_only_a_user_id(session):
    # what the app does; a delete-orphan cascade would reject it as an orphan on flush
    user = _user(session, 1)
    session.add(Playlist(hashid='mine1', user_id=user.id))
    session.flush()
    assert _playlists(session, 'mine1') == ['mine1']


def test_a_user_without_playlists_still_deletes(session):
    user = _user(session, 1)
    session.delete(user)
    session.flush()
    assert session.get(AltcenUser, user.id) is None
