from sqlalchemy import func, select

from ytac import db


def _get(base, term):
    return base.session.scalar(
        select(db.Findtext).where(func.lower(db.Findtext.term) == func.lower(term)))


def add(base, term):
    if _get(base, term):
        return False
    base.session.add(db.Findtext(term=term))
    base.session.commit()
    return True


def remove(base, term):
    obj = _get(base, term)
    if not obj:
        return False
    base.session.delete(obj)
    base.session.commit()
    return True


def set_twitter(base, term, on=True):
    obj = _get(base, term)
    if not obj:
        return False
    obj.twitter = on
    base.session.commit()
    return True


def find(base):
    return base.session.execute(
        select(db.Findtext).order_by(db.Findtext.term)
    ).scalars().all()
