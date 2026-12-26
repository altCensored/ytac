"""Video lists of removed channels from Filmot (filmot.com), which the Wayback Machine often never saw.

Every request costs credits (getchannels 1 per 20 channels, getchannelvideos 3 per 200 videos), so what
comes back is stored (filmot_channel, filmot_video) and not asked for again."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert

from ytac import config, db, sources, videos

_API = 'https://apiv1.filmot.com/api/v1'
_PROFILE_COST, _VIDEOS_COST = 1, 3
_PROFILES, _CHANNELS, _ROWS = 20, 10, 200    # per request: getchannels, getchannelvideos (channels x per channel)
# every field that costs no extra credits. Left out: raw subtitles (10 videos a request instead of 200), and
# the channel's previous values and video statistics (3 credits instead of 1)
_VIDEO_COLUMNS = ('description,autosubs,manualsubs,category,viewcount,likecount,isunlisted,islivestream,license,'
                  'channelsubcount,channelcountryname,ispartialdata,lastfetchdate')
_CHANNEL_COLUMNS = 'description,biography,wordcloud,growth,subscribergrowth'
_SINCE = '2005-01-01'                        # subscriber history: all of it, not the default five years
_ASK_AGAIN = timedelta(days=365)             # a channel Filmot didn't know
_INTERVAL, _TIMEOUT = 1, 90
MAX_VIDEOS = 5000                           # a channel: 75 credits


class OutOfCredits(Exception):
    """The month's allowance, or --max-credits, is used up."""


class Api:
    def __init__(self, key, max_credits=None):
        self.key, self.max_credits, self.spent = key, max_credits, 0

    def get(self, endpoint, cost, **query):
        if self.max_credits is not None and self.spent + cost > self.max_credits:
            raise OutOfCredits(f'--max-credits {self.max_credits} reached')
        time.sleep(_INTERVAL)
        request = urllib.request.Request(f'{_API}/{endpoint}?{urllib.parse.urlencode(query)}',
                                         headers={'X-API-Key': self.key, 'User-Agent': 'ytac'})
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                body = json.load(response)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                raise OutOfCredits('Filmot answered 429') from e
            raise
        self.spent += cost
        return body


def _targets(base, url=None):
    """Removed channels still to ask about: those added already removed (never synced) first, then fewest
    videos in ytac first. Hidden ones and those excluded from 'wayback sync' (year 2999) are left out."""
    s, c = db.Source, db.FilmotChannel
    stale = datetime.now(timezone.utc) - _ASK_AGAIN
    count = (select(func.count()).select_from(db.content_table)
             .where(db.content_table.c.source_id == s.id).scalar_subquery())
    stmt = (select(s).outerjoin(c, c.channel_id == s.extractor_data)
            .where(s.deleted.is_(True), s.extractor_data.like('UC%'), s.hidden.is_(False),
                   or_(s.wayback_next.is_(None), s.wayback_next < datetime(2999, 1, 1, tzinfo=timezone.utc)),
                   or_(c.channel_id.is_(None), c.found.is_(False) & (c.asked_at < stale),
                       c.found.is_(True) & c.videos_at.is_(None)))
            .order_by((s.added_date >= s.deleted_date).desc().nulls_last(), count, s.id))
    if url:
        found = sources.find(base, url)
        stmt = stmt.where(s.id == (found[0].id if found else None))
    return base.session.scalars(stmt).all()


def _fill(row, **values):
    """Set the values on row's empty fields only: what ytac already has stays."""
    for name, value in values.items():
        if value not in (None, '', []) and getattr(row, name) in (None, '', []):
            setattr(row, name, value)


def _day(value):
    return date.fromisoformat(value) if value else None


def _fill_source(source, profile, video_count):
    views = profile.get('totalviewcount')       # -1: Filmot doesn't know
    _fill(source, description=profile.get('description'), channel_follower_count=profile.get('subcount'),
          view_count=views if views is not None and views >= 0 else None,
          published_at=_day(profile.get('joindate')), video_count=video_count or None,
          tags=[w['text'] for w in profile.get('wordcloud') or []])
    if source.title in (None, '', source.extractor_data):
        source.title = profile.get('name') or source.title


def _profiles(base, api, channels):
    """Store what Filmot knows about channels (one request) and give a channel without a handle its
    handle or username, so 'wayback sync' searches those pages too. Its other empty fields are filled."""
    answer = {r['channelid']: r for r in api.get('getchannels', _PROFILE_COST,
                                                 channelID=','.join(s.extractor_data for s in channels),
                                                 columns=_CHANNEL_COLUMNS, startDate=_SINCE)}
    now = datetime.now(timezone.utc)
    for source in channels:
        r = answer.get(source.extractor_data)
        counts = (r or {}).get('counts') or {}
        row = dict(asked_at=now, data=r, found=r is not None, handle=(r or {}).get('handle'),
                   username=(r or {}).get('username'),
                   video_count=(counts.get('indexedvideos') or 0) + (counts.get('partialdatavideos') or 0))
        base.session.execute(insert(db.FilmotChannel).values(channel_id=source.extractor_data, **row)
                             .on_conflict_do_update(index_elements=['channel_id'], set_=row))
        if r:
            _fill_source(source, r, row['video_count'])
        name = row['handle'] or row['username']
        if name and not source.uploader_id:
            source.uploader_id = name
            source.wayback_next = None
    base.session.commit()


def _groups(rows):
    """(channel rows, videos per channel and page): as many channels per request as their video counts fit."""
    group = []
    for row in sorted(rows, key=lambda r: r.video_count or 0):
        if group and (len(group) == _CHANNELS or (len(group) + 1) * (row.video_count or 0) > _ROWS):
            yield group, _ROWS // len(group)
            group = []
        group.append(row)
    if group:
        yield group, _ROWS // len(group)


def _store(base, videos_, asked=None):
    """asked: the channel, when the request named only one, for a video Filmot returns without its ID."""
    for v in videos_:
        channel_id = v['channelid'] or asked
        if not channel_id:
            base.log(f'[filmot] {v["id"]}: no channel ID, skipped')
            continue
        row = dict(data=v, channel_id=channel_id, title=v.get('title'), description=v.get('description'),
                   published=_day(v.get('uploaddate')),
                   duration=v.get('duration'), view_count=v.get('viewcount'),
                   fetched_at=datetime.now(timezone.utc))
        base.session.execute(insert(db.FilmotVideo).values(video_id=v['id'], **row)
                             .on_conflict_do_update(index_elements=['video_id'], set_=row))
    base.session.commit()


def _add(base, source, row, max_videos):
    """Add the channel's newest max_videos stored Filmot videos as deleted and mark it done.
    Returns {kind: count}."""
    f = db.FilmotVideo
    counts = {'created': 0, 'linked': 0}
    for v in base.session.scalars(select(f).where(f.channel_id == row.channel_id)
                                  .order_by(f.published.desc().nulls_last(), f.video_id).limit(max_videos)).all():
        meta = {'title': v.title, 'description': v.description, 'duration': v.duration,
                'published': v.published, 'view_count': v.view_count,
                'category': (v.data or {}).get('category') or None}
        kind = videos.add_deleted(base, source, v.video_id, meta)
        counts[kind] += 1
        video = base.session.scalars(select(db.Video).where(db.Video.extractor_data == v.video_id)).one()
        _fill(video, **meta)     # a video ytac had: what it lacks
        if kind == 'created' and (v.data or {}).get('islivestream'):
            video.live_status = 'was_live'

    row.videos_at = datetime.now(timezone.utc)
    base.session.commit()
    return counts


def _videos(base, api, channels, max_videos=MAX_VIDEOS):
    """Fetch, store and add the videos of channels {id: source} that Filmot knows, the newest
    max_videos of each (pages come newest first)."""
    rows = base.session.scalars(select(db.FilmotChannel).where(
        db.FilmotChannel.channel_id.in_(channels), db.FilmotChannel.found.is_(True))).all()
    for group, per in _groups(rows):
        left, page = {r.channel_id: r for r in group}, 1
        while left:
            got = api.get('getchannelvideos', _VIDEOS_COST, channelID=','.join(left), countPerChannel=per,
                          page=page, columns=_VIDEO_COLUMNS)
            _store(base, got, next(iter(left)) if len(left) == 1 else None)
            for uc in list(left):
                # its last page. One without an ID may be any channel's: at worst one more page is asked for
                last = sum(v['channelid'] in (uc, None) for v in got) < per
                if not last and page * per >= max_videos:
                    base.log(f'[filmot] {uc}: cut short at --max-videos {max_videos}, '
                             f'Filmot counts {left[uc].video_count}')
                if last or page * per >= max_videos:
                    counts = _add(base, channels[uc], left.pop(uc), max_videos)
                    base.log(f'[filmot] {uc} {channels[uc].title}: ' +
                             ', '.join(f'{k} {n}' for k, n in counts.items()))
            if left and page % 10 == 0:
                base.log(f'[filmot] {", ".join(left)}: {page * per} videos each, {api.spent} credit(s) spent')
            page += 1


def sync(base, url=None, limit=None, max_credits=None, max_videos=MAX_VIDEOS):
    """Ask Filmot about removed channels (all still to ask, or the one at url) and add their videos.
    Stops cleanly when the credits run out; the next run goes on from there. Returns the credits spent,
    None if url isn't a channel still to ask about."""
    if not config.FILMOT_API_KEY:
        raise RuntimeError('YTAC_FILMOT_API_KEY is not set')
    targets = _targets(base, url)[:limit]
    if url and not targets:
        return None
    base.log(f'[filmot] {len(targets)} removed channel(s) to ask about')
    api = Api(config.FILMOT_API_KEY, max_credits)
    try:
        for i in range(0, len(targets), _PROFILES):
            batch = targets[i:i + _PROFILES]
            known = set(base.session.scalars(select(db.FilmotChannel.channel_id).where(
                db.FilmotChannel.channel_id.in_([s.extractor_data for s in batch]),
                db.FilmotChannel.found.is_(True))))     # resumed: profile already paid for
            new = [s for s in batch if s.extractor_data not in known]
            if new:
                _profiles(base, api, new)
            _videos(base, api, {s.extractor_data: s for s in batch}, max_videos)
    except OutOfCredits as e:
        base.log(f'[filmot] stopped: {e}')
    base.log(f'[filmot] {api.spent} credit(s) spent')
    return api.spent
