"""Videos of a channel that the Wayback Machine knows and ytac lacks (metadata only).

Ids come from the channel's archived pages and RSS feed; each is checked on its own archived
watch page. On a channel that isn't deleted, only videos YouTube no longer serves are added."""
import gzip
import html
import http.client
import json
import re
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import requests
from sqlalchemy import or_, select

from ytac import config, db, proxies, sources, sync, videos
from ytac.attempts import redact

_BASE = 'https://web.archive.org'
_USER_AGENT = 'ytac wayback recovery'
_RETRY = timedelta(days=1)
_AGAIN = timedelta(days=365)
_EXCLUDED_YEAR = 2999
_POPULAR_PAGES = 40    # a big channel has thousands; the list changes slowly
_TIMEOUT = 60
_TRIES = 4
_INTERVAL = 2.0         # seconds between requests; at 1 s refused connections came every few requests
_MAX_CAPTURES = 6       # watch captures read per video before giving up on a title
_ID_PATTERNS = (r'"videoId":"([\w-]{11})"', r'data-context-item-id="([\w-]{11})"',
                r'<yt:videoId>([\w-]{11})<', r'watch\?v=([\w-]{11})(?![\w-])')


class Throttled(Exception):
    """Wayback answered 429: stop."""


class Failed(Exception):
    """A request that stayed unanswered: its result is unknown, not empty."""


class SavedRefusal(Failed):
    """The capture is a saved 429: asking again gives the same answer."""


def throttled(error):
    """True if Wayback itself answered 429. A replayed capture of the site's own 429 (YouTube
    refusing a crawler) carries Memento-Datetime: that is a bad capture, not a reason to stop."""
    return getattr(error, 'code', None) == 429 and 'memento-datetime' not in (
        name.lower() for name in (error.headers or {}))


def _get(base, url):
    """The body at url, at most one request every _INTERVAL seconds, retrying server and network errors."""
    for attempt in range(_TRIES):
        time.sleep(_INTERVAL if not attempt else 5 * 2 ** attempt)
        started = time.monotonic()
        try:
            request = urllib.request.Request(url, headers={'User-Agent': _USER_AGENT})
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                body = response.read()
                encoding = (response.headers.get('Content-Encoding') or '').lower()
            # id_ replays keep the original encoding
            if encoding == 'br':
                import brotli   # comes with yt-dlp[default]
                try:
                    body = brotli.decompress(body)
                except brotli.error as e:
                    raise OSError(f'bad brotli: {e}') from e
            elif body[:2] == b'\x1f\x8b':
                body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error, http.client.HTTPException) as e:
            code = e.code if isinstance(e, urllib.error.HTTPError) else None
            base.log(f'[wayback] {e!r} after {time.monotonic() - started:.0f}s: {url}')
            if throttled(e):
                raise Throttled(url) from e
            if code == 429:
                raise SavedRefusal(url) from e
            if code and code < 500:
                break
        else:
            base.log(f'[wayback] {time.monotonic() - started:.1f}s {url}')
            return body.decode('utf-8', 'replace')
    raise Failed(url)


def _captures(base, url):
    """[(timestamp, original url)] of url's distinct 200 captures, oldest first."""
    query = {'url': url, 'output': 'json', 'fl': 'timestamp,original', 'filter': 'statuscode:200',
             'collapse': 'digest', 'limit': 3000}
    body = _get(base, f'{_BASE}/cdx/search/cdx?{urllib.parse.urlencode(query)}')
    try:
        rows = json.loads(body) if body.strip() else []
    except ValueError as e:
        raise Failed(url) from e
    return sorted((ts, original) for ts, original in rows[1:])


def _page(base, ts, original):
    quoted = urllib.parse.quote(original, safe=":/?&=%#+,;@!$'()*[]~")
    return _get(base, f'{_BASE}/web/{ts}id_/{quoted}')


def _meta(page, attr, name):
    key = f'{attr}="{re.escape(name)}"'
    m = (re.search(rf'<meta[^>]+{key}[^>]+content="([^"]*)"', page)
         or re.search(rf'<meta[^>]+content="([^"]*)"[^>]+{key}', page))
    return html.unescape(m.group(1)) if m else None


def _json_after(page, marker):
    """The first object that follows marker, else {}. A page can set a variable to null before
    giving it the object."""
    for m in re.finditer(marker, page):
        try:
            value = json.JSONDecoder().raw_decode(page, m.end())[0]
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return {}


def _date(text):
    for value, fmt in ((text[:10], '%Y-%m-%d'), (text, '%b %d, %Y'), (text, '%d %b %Y')):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass


def parse_watch(page, vid):
    """{title, description, published, duration, view_count, channel_id, channel} from an archived
    watch page of any era; what the page doesn't say is None."""
    player = _json_after(page, r'ytInitialPlayerResponse\s*=\s*')
    details = player.get('videoDetails') or {}
    if details.get('videoId') != vid:
        player = details = {}
    micro = (player.get('microformat') or {}).get('playerMicroformatRenderer') or {}
    args = _json_after(page, r'ytplayer\.config\s*=\s*').get('args') or {}
    if args.get('video_id') not in (None, vid):
        args = {}
    uploader = re.search(r'class="yt-user-info">\s*<a href="/(?:channel|user)/[^"]+"[^>]*>([^<]+)</a>', page)
    author = re.search(r'itemprop="author"[^>]*>\s*<link itemprop="url"[^>]*>\s*<link itemprop="name" content="([^"]*)"', page)
    uploader = uploader or author
    legacy_date = re.search(r'watch-video-date"[^>]*>([^<]+)<', page) \
        or re.search(r'"dateText":\{"simpleText":"(?:[A-Za-z ]+ on |Premiered )?([A-Z][a-z]{2} \d{1,2}, \d{4})"', page)
    legacy_views = re.search(r'class="watch-view-count"[^>]*>\s*(\d[\d.,\s]*)', page)
    iso = re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', _meta(page, 'itemprop', 'duration') or '')
    length = re.search(r'"length_seconds":\s*"?(\d+)', page)

    title = details.get('title') or args.get('title') or _meta(page, 'property', 'og:title') \
        or _meta(page, 'name', 'title')
    date = micro.get('uploadDate') or micro.get('publishDate') or _meta(page, 'itemprop', 'datePublished') \
        or _meta(page, 'itemprop', 'uploadDate') or (legacy_date and html.unescape(legacy_date.group(1)).strip())
    duration = details.get('lengthSeconds') or args.get('length_seconds') or (length and length.group(1))
    if not duration and iso:
        hours, minutes, seconds = (int(x or 0) for x in iso.groups())
        duration = hours * 3600 + minutes * 60 + seconds
    views = details.get('viewCount') or args.get('view_count') or _meta(page, 'itemprop', 'interactionCount') \
        or (legacy_views and re.sub(r'\D', '', legacy_views.group(1)))
    return {
        'view_count': int(views) if str(views or '').isdigit() else None,
        'title': re.sub(r'\s+-\s+YouTube$', '', title) if title else None,
        'description': details.get('shortDescription') or _meta(page, 'property', 'og:description')
        or _meta(page, 'name', 'description'),
        'published': _date(date) if date else None,
        'duration': int(duration) if duration else None,
        'channel_id': details.get('channelId') or args.get('ucid') or _meta(page, 'itemprop', 'channelId'),
        'channel': details.get('author') or args.get('author') or (uploader and html.unescape(uploader.group(1)).strip()),
    }


def _listed_ids(base, source, unread):
    """{video id: True if the channel's own RSS feed listed it} over every archived listing."""
    uc = source.extractor_data
    urls = [f'youtube.com/channel/{uc}', f'youtube.com/channel/{uc}/videos',
            f'youtube.com/feeds/videos.xml?channel_id={uc}']
    if source.uploader_id:
        prefix = '' if source.uploader_id.startswith('@') else 'user/'
        urls.append(f'youtube.com/{prefix}{source.uploader_id}')
    found = {}
    for url in urls:
        try:
            captures = _captures(base, url)
        except Failed:
            unread.append(url)
            continue
        base.log(f'[wayback] {url}: {len(captures)} capture(s)')
        for ts, original in captures:
            try:
                page = _page(base, ts, original)
            except Failed:
                unread.append(f'{ts} {original}')
                continue
            for pattern in _ID_PATTERNS:
                # only a feed entry is the channel's own; a watch link in its description can be anyone's
                own = 'feeds/videos.xml' in url and 'yt:videoId' in pattern
                for vid in re.findall(pattern, page):
                    found[vid] = found.get(vid, False) or own
    return found


# a video's entry on a channel's video grid, up to the next one: the old HTML list, then the JSON one
_GRID = (r'data-context-item-id="([\w-]{11})"((?:(?!data-context-item-id=).)*?'
         r'<ul class="yt-lockup-meta-info">.*?</ul>)',
         r'"gridVideoRenderer":\{"videoId":"([\w-]{11})"((?:(?!"gridVideoRenderer").)*?'
         r'"viewCountText":\{"simpleText":"[^"]*")')


def grid_views(page):
    """{video id: views} as a channel's video grid shows them. The count is the largest number that
    starts an entry's meta line, so the page's language doesn't matter ('3 years ago' loses). A
    shortened count ('1.2M') gives too small a number, never too large: the caller keeps the highest."""
    found = {}
    for pattern in _GRID:
        for vid, entry in re.findall(pattern, page, re.S):
            meta = entry[entry.rfind('yt-lockup-meta-info'):] if 'yt-lockup-meta-info' in entry else entry
            counts = [int(re.sub(r'\D', '', n)) for n in re.findall(r'(?:<li>|"simpleText":")\s*(\d[\d.,\xa0 ]*)', meta)]
            if counts:
                found[vid] = max(found.get(vid, 0), *counts)
    return found


def _popular(base, source, unread):
    """{video id: highest views shown} from the archived 'most popular' pages of the channel,
    most viewed first."""
    names = [f'channel/{source.extractor_data}']
    if source.uploader_id:
        names.append(f'{"" if source.uploader_id.startswith("@") else "user/"}{source.uploader_id}')
    found = {}
    for name in names:
        url = f'youtube.com/{name}/videos'
        query = {'url': url, 'matchType': 'prefix', 'output': 'json', 'fl': 'timestamp,original',
                 'filter': ['statuscode:200', 'original:.*sort=p.*'], 'collapse': 'digest', 'limit': 3000}
        try:
            body = _get(base, f'{_BASE}/cdx/search/cdx?{urllib.parse.urlencode(query, doseq=True)}')
            captures = json.loads(body)[1:] if body.strip() else []
        except (Failed, ValueError):
            unread.append(url)
            continue
        pages = _spread(sorted(captures), _POPULAR_PAGES)
        base.log(f'[wayback] {url}: {len(captures)} most-popular capture(s), reading {len(pages)}')
        for ts, original in pages:
            try:
                page = _page(base, ts, original)
            except Failed:
                unread.append(f'{ts} {original}')
                continue
            for vid, views in grid_views(page).items():
                found[vid] = max(found.get(vid, 0), views)
    return dict(sorted(found.items(), key=lambda item: -item[1]))


def _watch(base, vid):
    """(metadata from the oldest watch capture with a title or None, True if a lookup failed)."""
    try:
        # shortcut: exact URL only; a prefix search also finds &feature=... captures but takes up to
        # a minute and times out. Add it as a fallback if videos turn out to be missed
        captures = _captures(base, f'youtube.com/watch?v={vid}')
    except Failed:
        return None, True
    failed = False
    for ts, original in captures[:_MAX_CAPTURES]:
        try:
            meta = parse_watch(_page(base, ts, original), vid)
        except SavedRefusal:
            continue        # nothing to retry, so not a failed lookup
        except Failed:
            failed = True
            continue
        if meta['title']:
            return meta, failed
    return None, failed


def _youtube_session(base):
    http = requests.Session()
    proxy = config.VIDEO_PROXY or proxies.choose(base.session)
    if proxy:
        http.proxies = {'http': proxy, 'https': proxy}
    return http


def _on_youtube(base, http, vid):
    """True if YouTube still serves vid, False if it is unavailable, None if it didn't say. One
    oEmbed request, read as ytac-archive's maint deleted does."""
    time.sleep(0.2)
    try:
        status = http.head('https://www.youtube.com/oembed',
                           params={'url': f'https://www.youtube.com/watch?v={vid}'}, timeout=10).status_code
    except requests.RequestException as e:
        base.warn(f'[wayback] oEmbed check failed for {vid}: {redact(str(e))}')
        return None
    if status in (200, 401):    # 401: live, but oEmbed needs a login (licensed music)
        return True
    if status in (400, 403, 404):
        return False
    base.warn(f'[wayback] oEmbed answered {status} for {vid}')
    return None


def recover(base, url, popular=False):
    """Add the videos Wayback shows were on the channel at url. A video counts as the channel's if
    its watch page names the channel, or the channel's RSS feed listed it. For a channel that isn't
    deleted, a video ytac lacks is added only if YouTube says it is unavailable.
    popular: only the videos on the archived 'most popular' pages, most viewed first, with the view
    count shown there (a watch page's, from its oldest capture, is often far lower).
    Returns {'created', 'linked', 'live', 'unconfirmed', 'failed', 'unread'}, or None if url isn't
    a channel in ytac. Raises Throttled on a 429; what was added by then stays."""
    found = sources.find(base, url)
    source = found[0] if found else None
    if source is None or not source.extractor_data.startswith('UC'):
        return None
    http = None if source.deleted else _youtube_session(base)
    result = {key: [] for key in ('created', 'linked', 'live', 'unconfirmed', 'failed', 'unread')}
    views = _popular(base, source, result['unread']) if popular else {}
    listed = dict.fromkeys(views, False) if popular else _listed_ids(base, source, result['unread'])
    have = {v.extractor_data for v in source.videos}
    new = [vid for vid in views if vid not in have] if popular else sorted(set(listed) - have)
    base.log(f'[wayback] {len(listed)} id(s) listed, {len(new)} not on the channel in ytac')
    for number, vid in enumerate(new, 1):
        try:
            meta, failed = _watch(base, vid)
        except Throttled:
            raise
        except Exception:       # a page we can't read must not end the run
            base.warn(f'[wayback] {vid}: could not read its archived page\n{traceback.format_exc()}')
            meta, failed = None, True
        if meta and (meta['channel_id'] == source.extractor_data or listed[vid]):
            up = False
            if http and not base.session.scalar(select(db.Video.id).where(db.Video.extractor_data == vid)):
                up = _on_youtube(base, http, vid)
            if up is False:
                if views.get(vid):
                    meta = {**meta, 'view_count': max(meta.get('view_count') or 0, views[vid])}
                kind = videos.add_deleted(base, source, vid, meta)
            else:
                kind = 'live' if up else 'failed'
        else:
            kind = 'failed' if failed else 'unconfirmed'
        result[kind].append(vid)
        other = f' (channel {meta["channel_id"] or "not named"})' if kind == 'unconfirmed' and meta else ''
        base.log(f'[wayback] {number}/{len(new)} {vid} {kind}: {meta["title"] if meta else "(no title)"}{other}')
    return result


def _claim(base, shard):
    """Take the next due channel and move its date forward, so another node of the shard passes it
    by and a failed run retries it tomorrow. Never-done channels first, deleted ones newest first.
    None if nothing is due."""
    s = db.Source
    now = datetime.now(timezone.utc)
    source = base.session.scalars(
        select(s)
        # a channel id ends in one of SHARDS; this leaves out playlists and the orphan channel
        .where(s.extractor_data.like('UC%'), or_(*map(sources.shard_clause, [shard] if shard else sources.SHARDS)),
               s.hidden.is_(False), or_(s.wayback_next.is_(None), s.wayback_next <= now))
        .order_by(s.wayback_next.asc().nulls_first(), s.deleted.desc(), s.deleted_date.desc().nulls_last(),
                  s.added_date.desc().nulls_last(), s.id)
        .limit(1).with_for_update(skip_locked=True)).first()
    if source:
        source.wayback_next = now + _RETRY
    base.session.commit()
    return source


def sync_source(base, source, popular=False):
    """recover() one channel and set when it is due again. Returns recover's result.
    A removed channel with no alive_last is dated first, so the videos added get its date."""
    if source.deleted and not source.alive_last:
        try:
            set_dates(base, source)
        except Failed:
            base.warn(f'[wayback] could not date {source.extractor_data}; run: ytac wayback dates {source.extractor_data}')
    result = recover(base, source.extractor_data, popular)
    # an unread entry without a space is a whole listing, not one capture: stays due
    unlisted = any(' ' not in u for u in result['unread'])
    if not (source.wayback_next and source.wayback_next.year >= _EXCLUDED_YEAR):
        source.wayback_next = datetime.now(timezone.utc) + (_RETRY if unlisted else _AGAIN)
        base.session.commit()
    return result


def sync_due(base, shard=None):
    """sync_source every due channel (of shard), one at a time. A 429 ends the run."""
    def body(source):
        base.log(f'[wayback] {source.url}')
        result = sync_source(base, source)
        base.log('[wayback] ' + ', '.join(f'{kind} {len(items)}' for kind, items in result.items()))

    sync.for_each_source(base, iter(lambda: _claim(base, shard), None), body, 'wayback', fatal=(Throttled,))


_CHANNEL_ID = re.compile(r'(?:^|/channel/)(UC[\w-]{22})(?:[/?#]|$)')


def _channel_page(base, uc):
    """{'channel', 'description', 'image'} from an archived page of the channel, newest first of a few
    spread over its history (later ones often show only the removal), or None if no page names it."""
    for tab in ('/about', '', '/videos'):
        try:
            captures = _captures(base, f'youtube.com/channel/{uc}{tab}')
        except Failed:
            continue
        for ts, original in _spread(captures, 4)[::-1]:
            try:
                page = _page(base, ts, original)
            except Failed:
                continue
            name = _meta(page, 'property', 'og:title')
            if name and name != 'YouTube' and uc in page:
                image = _meta(page, 'property', 'og:image')
                # '=' encoded: 'maint thumbs' asks for another size, which Wayback doesn't have
                return {'channel': name, 'description': _meta(page, 'property', 'og:description'),
                        'image': image and f'{_BASE}/web/{ts}im_/{image.replace("=", "%3D")}'}
    return None


def add_removed(base, url, delta):
    """Track the channel at url (a /channel/UC... URL or the id) that YouTube has removed, named from an
    archived page, with YouTube's notice as the deletion reason, and dated by set_dates.
    Returns the source, or None if url names no channel id, YouTube doesn't say it is gone, or no
    archived page names it."""
    m = _CHANNEL_ID.search(url)
    if not m:
        return None
    uc = m.group(1)
    reason = sources.confirm_deleted(base, SimpleNamespace(extractor_data=uc, url=url))
    found = reason and _channel_page(base, uc)
    if not found:
        return None
    source = sources.add_deleted(base, uc, found, delta)
    if source:
        source.deleted_reason = reason
        source.thumbnail_ytapi = found['image']     # where 'maint thumbs' takes the channel image from
        base.session.commit()
        sources.upload_channel_image(base, source)
        try:
            set_dates(base, source)
        except Failed:
            base.warn(f'[wayback] could not date {uc}; run: ytac wayback dates {uc}')
    return source


_DATE_FETCHES = 12      # archived pages read per channel when dating its removal
# whole sentences: the bare words also sit in live pages' script strings
_GONE = re.compile(r'This (?:account has been terminated|channel was removed|channel does not exist)')


def _classify(page, uc):
    """'alive', 'gone' or None for an archived channel page."""
    metadata = '"channelMetadataRenderer":{' in page
    if _GONE.search(page) and not metadata:
        return 'gone'
    if (metadata and uc in page) or (uc in page and re.search(r'<meta property="og:title" content="[^"]', page)):
        return 'alive'
    return None


def _status_captures(base, uc, uploader_id, since):
    """[(timestamp, url, status)] of the channel's pages from since on, one per day and URL, oldest first."""
    urls = [f'youtube.com/channel/{uc}', f'youtube.com/channel/{uc}/about', f'youtube.com/channel/{uc}/videos']
    if uploader_id:
        urls.append(f'youtube.com/{"" if uploader_id.startswith("@") else "user/"}{uploader_id}')
    found = []
    for url in urls:
        query = {'url': url, 'output': 'json', 'fl': 'timestamp,original,statuscode', 'collapse': 'timestamp:8',
                 'from': since.strftime('%Y%m%d'), 'limit': 5000}
        body = _get(base, f'{_BASE}/cdx/search/cdx?{urllib.parse.urlencode(query)}')
        rows = json.loads(body) if body.strip() else []
        # a 404 counts only on the channel's own URL: a missing tab or an old user name proves nothing
        found += [(ts, original, status) for ts, original, status in rows[1:]
                  if status == '200' or (status == '404' and url == f'youtube.com/channel/{uc}')]
    return sorted(found)


def _bisect(items, look):
    """(last alive, first gone) of the captures, either may be None, by bisection; look(item) returns 'alive',
    'gone' or None (dropped). Assumes alive turns to gone once."""
    items = list(items)
    alive = gone = None
    low, high, fetched = 0, len(items), 0
    while low < high and fetched < _DATE_FETCHES:
        mid = (low + high) // 2
        state = look(items[mid])
        fetched += 1
        if state == 'alive':
            alive, low = items[mid], mid + 1
        elif state == 'gone':
            gone, high = items[mid], mid
        else:
            del items[mid]
            high -= 1
    return alive, gone


def set_dates(base, source):
    """Date a removed channel from its archived pages: alive_last is the latest proof it was up (its newest
    video, or an archived page that shows it), deleted_date the earliest proof it was gone, when that is
    earlier than the stored date or the channel was seen alive after it. A stored date earlier than
    alive_last moves up to it. Videos that shared the old deleted_date move too. Nothing is known without an
    archived page: the channel keeps its dates (alive_last: its newest video)."""
    uc = source.extractor_data
    day = lambda ts: datetime.strptime(ts[:8], '%Y%m%d').date()
    last = max((v.published for v in source.videos if v.published), default=None)

    def look(item):
        ts, original, status = item
        if status == '404':
            return 'gone'
        try:
            return _classify(_page(base, ts, original), uc)
        except Failed:
            return None

    alive, gone = _bisect(_status_captures(base, uc, source.uploader_id, last or datetime(2005, 1, 1)), look)
    if alive:
        last = max(filter(None, [last, day(alive[0])]))
    old = source.deleted_date
    new = old
    if gone and (old is None or day(gone[0]) < old or (last and last > old)):
        new = day(gone[0])
    elif last and old and last > old:
        new = last
    source.alive_last = last
    if new != old:
        if old:
            for video in source.videos:
                if video.deleted and video.deleted_date == old:
                    video.deleted_date = new
        source.deleted_date = new
    base.session.commit()


def dates(base, url=None):
    """set_dates for the removed channel at url, or for every deleted channel with no alive_last. Returns the
    channels dated, as (source, old deleted_date)."""
    s = db.Source
    stmt = select(s).where(s.deleted.is_(True), s.extractor_data.like('UC%'))
    found = sources.find(base, url) if url else base.session.scalars(stmt.where(s.alive_last.is_(None))).all()
    done = []
    for source in found:
        if source.deleted and source.extractor_data.startswith('UC'):
            old = source.deleted_date
            set_dates(base, source)
            done.append((source, old))
    return done


def _spread(items, count):
    """Up to count items, evenly spaced from the first to the last."""
    if len(items) <= count:
        return items
    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def _counts(base, vid):
    """(highest view count or None, upload date or None, True if a lookup failed) over up to
    _MAX_CAPTURES watch captures spread over time."""
    try:
        captures = _captures(base, f'youtube.com/watch?v={vid}')
    except Failed:
        return None, None, True
    views = published = None
    failed = False
    for ts, original in _spread(captures, _MAX_CAPTURES):
        try:
            meta = parse_watch(_page(base, ts, original), vid)
        except SavedRefusal:
            continue
        except Throttled:
            raise
        except Exception:       # unanswered, or a page we can't read
            failed = True
            continue
        if meta['view_count'] is not None:
            views = max(views or 0, meta['view_count'])
        published = published or meta['published']
    return views, published, failed


def fill(base, url):
    """Fill the empty view counts and upload dates of the archived deleted videos of the channel at
    url from their archived watch pages. A value ytac has is never changed; a count is the highest
    seen in a capture, so a minimum. Returns {'filled', 'nothing', 'failed'}, or None if url isn't
    a channel in ytac. Raises Throttled on a 429; what was filled by then stays."""
    found = sources.find(base, url)
    source = found[0] if found else None
    if source is None or not source.extractor_data.startswith('UC'):
        return None
    wanted = [v for v in source.videos
              if v.deleted and (v.ac_exists or v.ia_exists) and (v.view_count is None or v.published is None)]
    base.log(f'[wayback] {len(wanted)} archived video(s) without a view count or date')
    result = {key: [] for key in ('filled', 'nothing', 'failed')}
    for number, video in enumerate(wanted, 1):
        vid = video.extractor_data
        views, published, failed = _counts(base, vid)
        got = []
        if video.view_count is None and views is not None:
            video.view_count = views
            got.append(f'views {views}')
        if video.published is None and published:
            video.published = published
            got.append(f'published {published}')
        base.session.commit()
        kind = 'filled' if got else 'failed' if failed else 'nothing'
        result[kind].append(vid)
        base.log(f'[wayback] {number}/{len(wanted)} {vid} {kind} {", ".join(got)}')
    return result
