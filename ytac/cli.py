import argparse
import sys
from datetime import date, timedelta

import yt_dlp

from ytac import __version__, config, filmot, proxies, sync, sources, videos, views, wayback, ytdl
from ytac.attempts import redact
from ytac.maint import dates as maint_dates, live as maint_live, yt as maint_yt
from ytac.base import YtacBase


class _C:
    NONE = '\033[0m'
    BOLD = '\033[1m'
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    HEADER = '\033[95m'


def _error(msg):
    sys.stderr.write(f'error: {msg}\n')
    sys.exit(1)


def _build_base(args):
    dburl = args.db or config.DATABASE_URL
    if not dburl:
        _error('no database URL — set YTAC_DATABASE_URL or pass --db postgresql://...')

    ytdl_args = dict(cookies=args.cookies, proxy=args.proxy, netrc=args.netrc, verbose=args.verbose)
    params = ytdl.ytdl_params('source', **ytdl_args)
    video_params = ytdl.ytdl_params('video', **ytdl_args)
    if args.verbose:
        for kind, p in (('source', params), ('video', video_params)):
            sys.stderr.write(f"[ytac] {kind} proxy: {redact(p.get('proxy')) or 'none'}\n")

    base = YtacBase(dburl, params=params, video_params=video_params)
    sync.init(base)
    return base


# --- dispatch ---

def _cmd_init(args):
    base = _build_base(args)
    if args.create_views:
        views.create_all(base.session)


def _cmd_fetch(args):
    base = _build_base(args)
    sync.fetch(base, url=args.url, force=args.force, shard=args.shard)


def _cmd_sync(args):
    base = _build_base(args)
    sync.sync(base, url=args.url, force=args.force, shard=args.shard)


def _cmd_refresh(args):
    base = _build_base(args)
    sync.refresh(base)


def _set_archive(source, level):
    source.archive_full = level == 'all'
    source.archive_part = level == 'top'
    source.archive_latest = level == 'latest'


def _cmd_channel_add(args):
    base = _build_base(args)
    delta = timedelta(days=args.delta)
    try:
        added = sources.add(base, args.url, delta)
    except yt_dlp.DownloadError as e:
        try:
            added = wayback.add_removed(base, args.url, delta)
        except wayback.Throttled:
            _error('Wayback answered 429, nothing added; run again later')
        if not added:
            _error(f'could not fetch {args.url}: {ytdl.strip_ansi(str(e))}')
        print(f'added as deleted: {added.title} ({added.deleted_reason})')
        print(f'search for its videos: ytac wayback sync {added.extractor_data}')
        if args.archive != 'none':
            print(f'--archive {args.archive} not applied: a deleted channel keeps no archive level')
        return
    if not added:
        _error('channel already tracked')
    if args.archive != 'none':
        _set_archive(added, args.archive)
        base.session.commit()
    if args.sync:
        # the added row, not args.url: an @name is stored by channel id
        sync.for_each_source(base, [added], lambda s: sync.sync_source(base, s, force=True), 'sync')


def _cmd_channel_remove(args):
    base = _build_base(args)
    if not sources.remove(base, args.url):
        _error('no matching channel found')


def _cmd_channel_enable(args):
    base = _build_base(args)
    if not sources.enable(base, args.url):
        _error('no matching channel found')


def _cmd_channel_disable(args):
    base = _build_base(args)
    if not sources.disable(base, args.url):
        _error('no matching channel found')



def _cmd_channel_hide(args):
    base = _build_base(args)
    changed = sources.hide(base, args.url, channel_too=args.channel_too)
    if changed is None:
        _error('no matching channel found')
    print(f'{changed} videos hidden; the site shows it after the next view refresh')


def _cmd_channel_unhide(args):
    base = _build_base(args)
    changed = sources.unhide(base, args.url)
    if changed is None:
        _error('no matching channel found')
    print(f'{changed} videos unhidden; the site shows it after the next view refresh')


def _archive_label(source):
    if source.archive_full:
        return 'all'
    if source.archive_part:
        return 'top'
    if source.archive_latest:
        return 'latest'
    return ''


def _cmd_proxies(args):
    from datetime import datetime, timezone
    base = _build_base(args)
    since = proxies.cycle_start(datetime.now(timezone.utc), config.PROXY_CYCLE_DAY)
    used = proxies.usage(base.session, since)
    print(f'Cycle since {since:%Y-%m-%d} (renews on day {config.PROXY_CYCLE_DAY}); bytes are upload_attempt.video_filesize of attempts that downloaded')
    urls = {proxies.key(u) for u in config.PROXY_POOL}
    rows = [(k, 'pool' if k in urls else 'other', *used.get(k, (0, 0))) for k in sorted(urls | set(used))]
    if not rows:
        print('No proxy in YTAC_PROXY_POOL and none used this cycle.')
    for k, where, size, count in rows:
        print(f'{k:<45} {where:<6} {size / 1e9:>9.2f} GB {count:>7} attempts')


def _cmd_channel_status(args):
    import shutil
    base = _build_base(args)
    label = f'Sources for {args.url}' if args.url else 'Sources'
    width = shutil.get_terminal_size().columns
    sep = '─' * width

    result = sources.find_filtered(base, args.url,
                                   deleted=args.deleted,
                                   disabled=args.disabled,
                                   archive=args.archive,
                                   shard=args.shard)

    if args.brief:
        for source in result:
            title = source.title[:20] if source.title else ''
            print(f'{title:<20} {source.url}')
        return

    print(f'\n{label}:\n{sep}')
    for source in result:
        saved = source.videos_saved
        total = source.videos_total
        vdeleted = source.videos_deleted
        live = source.videos_live
        newest = source.video_newest
        known = source.sync_next is not None

        color = (
            _C.HEADER if not source.allow
            else _C.BLUE if not known
            else _C.YELLOW if saved < total
            else _C.GREEN if total > 0
            else _C.RED
        )

        count_str = (
            color + _C.BOLD + str(saved) + _C.NONE
            + '/' + _C.YELLOW + str(live) + _C.NONE
            + ' of '
            + color + _C.BOLD + (str(total) if known else '?') + _C.NONE
            + ' ' + _C.RED + str(vdeleted) + _C.NONE + ' del'
        )
        next_str = str(source.sync_next.date()) if source.sync_next else ('overdue' if known else '?')
        delta_str = f'{source.delta.days}d' if source.delta else '?'
        archive = _archive_label(source) or 'none'
        print(f'[ {count_str} ] {source.url}')
        print(f'{source.title or ""}; Newest: {newest}')
        print(f'Delta:{delta_str}; Next:{next_str}; Enabled:{source.allow}; Archive:{archive}; Deleted:{source.deleted}; Emptied:{source.emptied_date or False}')
        views, subs = ('?' if n is None else n for n in (source.view_count, source.channel_follower_count))
        print(f'Views:{views}; Subs:{subs}; DeletedDate:{source.deleted_date or False}; Hidden:{source.hidden}; Mirrored:{source.ac_mirrored}')
        yt, ia, ac = (d or 'never' for d in (source.maint_yt_last, source.maint_ia_last, source.maint_ac_last))
        wayback_next = source.wayback_next.date() if source.wayback_next else 'due'
        print(f'MaintLast yt/ia/ac:{yt}/{ia}/{ac}; WaybackNext:{wayback_next}')
        print(sep)


def _cmd_channel_set(args):
    counts = args.views is not None or args.subs is not None
    if not any([args.archive, args.delta is not None, args.deleted is not None, args.no_deleted, counts]):
        _error('channel set requires at least one flag: --archive, --delta, --deleted, --no-deleted, --views, --subs')

    base = _build_base(args)
    matched = sources.find(base, args.url)
    if not matched:
        _error('no matching channel found')
    source = matched[0]

    # on a live channel sync and 'maint yt' would overwrite them
    if counts and (args.no_deleted or not (source.deleted or args.deleted is not None)):
        _error('--views and --subs are only for a deleted channel')
    if args.views is not None:
        source.view_count = args.views
    if args.subs is not None:
        source.channel_follower_count = args.subs

    if args.archive:
        _set_archive(source, args.archive)

    if args.delta is not None:
        source.delta = timedelta(days=args.delta)

    if args.deleted is not None:
        # same path as a deletion found by sync: disabled, archive levels cleared, videos deleted
        deleted_date = None
        if args.deleted != 'today':
            try:
                deleted_date = date.fromisoformat(args.deleted)
            except ValueError:
                _error(f'invalid date: {args.deleted!r} — expected YYYY-MM-DD')
        sources.mark_deleted(base, source, None, deleted_date)

    if args.no_deleted:
        sources.mark_undeleted(base, source)

    base.session.commit()


def _cmd_wayback_sync(args):
    if (args.fill or args.popular) and not args.url:
        _error('--fill and --popular need a channel URL')
    if args.fill and args.popular:
        _error('--fill and --popular cannot be combined')
    base = _build_base(args)
    try:
        if not args.url:
            wayback.sync_due(base, args.shard)
            return
        if args.fill:
            result = wayback.fill(base, args.url)
        else:
            found = sources.find(base, args.url)
            channel = found and found[0].extractor_data.startswith('UC')
            result = wayback.sync_source(base, found[0], args.popular) if channel else None
    except wayback.Throttled:
        _error('Wayback answered 429, stopped; what was added stays, run again later')
    if result is None:
        _error('not a channel in ytac (a UC… URL or id)')
    for kind in ('created', 'linked', 'live', 'filled', 'failed', 'unread'):
        for item in result.get(kind, []):
            print(f'{kind} {item}')
    print(', '.join(f'{kind} {len(items)}' for kind, items in result.items()))


def _cmd_filmot_sync(args):
    if not config.FILMOT_API_KEY:
        _error('YTAC_FILMOT_API_KEY is not set')
    if args.max_videos < 1:
        _error('--max-videos must be at least 1')
    base = _build_base(args)
    if filmot.sync(base, args.url, args.limit, args.max_credits, args.max_videos) is None:
        _error('not a removed channel still to ask Filmot about')


def _cmd_wayback_dates(args):
    base = _build_base(args)
    try:
        done = wayback.dates(base, args.url)
    except wayback.Throttled:
        _error('Wayback answered 429, stopped; what was dated stays, run again later')
    if args.url and not done:
        _error('not a removed channel in ytac (a UC… URL or id)')
    for source, old in done:
        print(f'{source.extractor_data} {source.title}: alive until {source.alive_last or "?"}, '
              f'deleted {old or "?"} -> {source.deleted_date or "?"}')
    print(f'{len(done)} channel(s) dated')


def _cmd_video_list(args):
    base = _build_base(args)
    for video in videos.find(base, args.url):
        print(video.extractor_data)


def _cmd_video_refresh(args):
    raw = list(args.ids)
    if args.file:
        with open(args.file) as f:
            raw += [line for line in f if line.strip() and not line.lstrip().startswith('#')]
    ids = []
    for text in raw:
        vid = videos.video_id(text)
        if not vid:
            _error(f'not a YouTube video ID or URL: {text.strip()!r}')
        ids.append(vid)
    if not ids and not args.search:
        _error('give video IDs/URLs, --file or --search')
    base = _build_base(args)
    counts, unknown = videos.refresh_many(base, ids=ids, search=args.search, limit=args.limit)
    for vid in unknown:
        base.warn(f'[refresh] not in the DB: {vid}')
    summary = ', '.join(f'{n} {result}' for result, n in sorted(counts.items())) or 'nothing to refresh'
    base.log(f'[refresh] {summary}')


def _cmd_video_parents(args):
    base = _build_base(args)
    found = videos.find(base, args.url)
    if not found:
        _error('no matching video found')
    for video in found:
        for source in video.sources:
            print(source.url)


def _cmd_maint_yt(args):
    base = _build_base(args)
    maint_yt.run(base, force=args.force, shard=args.shard)


def _cmd_maint_live(args):
    base = _build_base(args)
    maint_live.run(base, url=args.url, shard=args.shard, limit=args.limit)


def _cmd_maint_dates(args):
    base = _build_base(args)
    maint_dates.run(base, limit=args.limit)


def _cmd_maint_status(args):
    import shutil
    base = _build_base(args)
    width = shutil.get_terminal_size().columns
    sep = '─' * width

    rows = sources.find_maint_status(
        base,
        never_yt=args.never_yt, before_yt=args.before_yt,
        never_ia=args.never_ia, before_ia=args.before_ia,
        never_ac=args.never_ac, before_ac=args.before_ac,
    )
    print(f'\nMaintenance status ({len(rows)} sources):\n{sep}')
    for source in rows:
        yt = str(source.maint_yt_last) if source.maint_yt_last else 'never'
        ia = str(source.maint_ia_last) if source.maint_ia_last else 'never'
        ac = str(source.maint_ac_last) if source.maint_ac_last else 'never'
        bracket = f'[yt:{yt}·ia:{ia}·ac:{ac}]'
        title = source.title[:20] if source.title else ''
        parts = []
        archive = _archive_label(source)
        if archive:
            parts.append(f'archive:{archive}')
        if not source.allow:
            parts.append(f'{_C.HEADER}disabled{_C.NONE}')
        if source.deleted:
            parts.append(f'{_C.RED}deleted{_C.NONE}')
        if source.emptied_date:
            parts.append(f'{_C.YELLOW}emptied{_C.NONE}')
        parts.append(source.url)
        print(f'{bracket} {title:<20} ' + ' · '.join(parts))
        print(sep)


# --- parser builders ---

def _add_global_args(parser):
    parser.add_argument('--db', metavar='URL', default=None,
                        help='PostgreSQL connection string (overrides YTAC_DATABASE_URL)')
    parser.add_argument('--cookies', metavar='FILE', default=None,
                        help='Cookie file for yt-dlp (overrides YTAC_SOURCE_COOKIES and YTAC_VIDEO_COOKIES)')
    parser.add_argument('--proxy', metavar='URL', default=None,
                        help='Proxy URL for yt-dlp (overrides YTAC_SOURCE_PROXY and YTAC_VIDEO_PROXY)')
    parser.add_argument('--netrc', action='store_true',
                        help='Use .netrc authentication')
    parser.add_argument('--verbose', action='store_true',
                        help='Show the proxies in use (login masked) and each yt-dlp request')


_CHANNEL_ADD_EPILOG = """\
examples:
  ytac channel add https://www.youtube.com/@name
      a live channel or playlist
  ytac channel add https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx
  ytac channel add UCxxxxxxxxxxxxxxxxxxxxxx
      a channel YouTube has removed: added as deleted, with its name, description and image
      from the Wayback Machine, and dated by 'ytac wayback dates'. Needs the channel ID (a @name or /user/ URL won't do).
      Then find its videos: ytac wayback sync UCxxxxxxxxxxxxxxxxxxxxxx"""

_SYNC_EPILOG = """\
examples:
  ytac sync https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx
      one channel, if it is due
  ytac sync UCxxxxxxxxxxxxxxxxxxxxxx
      the same, by channel ID
  ytac sync UCxxxxxxxxxxxxxxxxxxxxxx --force
      one channel now, due or not
  ytac sync --shard A
      every due channel whose ID ends in A (what ytac_sync@A.service runs)
  ytac sync
      every due channel

which channels are due:
  disabled and deleted ones are skipped. A synced one is due again after its delta,
  a failed one after a day (or later, if YouTube gave nothing to list).
  A channel is claimed before it is synced, so a shard can run on several nodes.
  A URL, ID or --force claims nothing: don't run those on two nodes at once."""

_WAYBACK_SYNC_DESCRIPTION = """\
Add the videos the Wayback Machine knows a channel had and ytac lacks.

Only database rows are added (as deleted videos): no video file is downloaded or uploaded.
To get the files back: ytac-archive recover"""

_WAYBACK_DATES_EPILOG = """\
examples:
  ytac wayback dates
      every removed channel that has no alive_last yet (one added by 'ytac channel add' is dated on the spot)
  ytac wayback dates https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx
      this one channel, again if you like
  ytac wayback dates UCxxxxxxxxxxxxxxxxxxxxxx
      the same, by channel ID

what it does, per channel (about 8 archived pages, 2 s apart):
  alive_last    the latest proof the channel was up: its newest video, or an archived page that shows it
  deleted_date  the earliest archived page that shows it gone, if that is earlier than the stored date or the
                channel was seen alive after it; videos that shared the old date move with it
A channel with no archived page keeps its dates. A "429 Too Many Requests" ends the run; what was dated stays."""

_WAYBACK_SYNC_EPILOG = """\
examples:
  ytac wayback sync https://www.youtube.com/channel/UCxxxxxxxxxxxxxxxxxxxxxx
      search one channel now, due or not
  ytac wayback sync UCxxxxxxxxxxxxxxxxxxxxxx
      the same, by channel ID
  ytac wayback sync UCxxxxxxxxxxxxxxxxxxxxxx --popular
      a very large channel: only its most viewed videos, most viewed first
  ytac wayback sync --shard A
      every due channel whose ID ends in A (what ytac_wayback@A.service runs)
  ytac wayback sync
      every due channel, all four shards
  ytac wayback sync UCxxxxxxxxxxxxxxxxxxxxxx --fill
      add nothing; fill empty view counts and dates of the channel's archived videos

which channels are due:
  never searched first (deleted before live), then those searched a year ago.
  A channel marked deleted is due again. A failed one is retried the next day.
  Hidden channels are skipped; source.wayback_next in the year 2999 excludes one.
  A channel is claimed before it is searched, so a shard can run on several nodes.
  A removed channel with no alive_last is dated first, as by 'ytac wayback dates'.

output, per channel:
  created      videos added
  linked       videos ytac had, now linked to this channel
  live         still on YouTube, so not added
  unconfirmed  nothing shows they are this channel's, so not added
  failed       could not be checked
  unread       archived pages that could not be read

A "429 Too Many Requests" from the Wayback Machine ends the run; what was added stays."""


_MAINT_DATES_EPILOG = """\
examples:
  ytac maint dates --limit 50
      a first try: look up 50 videos (1 quota unit)
  ytac maint dates --limit 250000
      half of a large backlog (5,000 units); run the rest another day
  ytac maint dates
      every live video that has no upload date

quota (YouTube Data API v3, key YTAC_YT_API_KEY):
  1 unit per 50 videos, so 500,000 videos cost 10,000 units: a whole day of the default quota.
  The quota is per Google Cloud project, shared with 'ytac maint yt' and 'ytac maint live', and resets
  at midnight Pacific time (07:00 or 08:00 UTC). A used-up quota would make those fail until then.

Only live (not deleted) videos are looked up. Ones the API doesn't list (private, removed) stay empty and
are looked up again by the next run. A refused request (quota, key) stops the run; what was filled stays,
so run it again later."""


def _add_force(parser):
    parser.add_argument('-f', '--force', action='store_true',
                        help='Bypass scheduling — run even if not yet due')


def _add_shard(parser):
    parser.add_argument('--shard', choices=[*sources.SHARDS, sources.SHARD_OTHER], default=None,
                        metavar='A|Q|g|w|other',
                        help=('Process only sources whose ID ends with this character; '
                              "'other' is every ID ending in none of A, Q, g, w (the playlists)"))


def _add_source_filters(parser):
    parser.add_argument('--deleted', action='store_true', default=False,
                        help='Show only deleted sources')
    parser.add_argument('--disabled', action='store_true', default=False,
                        help='Show only disabled sources')
    parser.add_argument('--archive', choices=['all', 'top', 'latest', 'none'], default=None,
                        help='Filter by archive level')
    _add_shard(parser)


def main():
    root = argparse.ArgumentParser(
        prog='ytac',
        description='ytac — YouTube archive companion',
    )
    _add_global_args(root)
    root.add_argument('-v', '--version', action='version', version=f'%(prog)s {__version__}')
    sub = root.add_subparsers(dest='command', metavar='command')
    sub.required = True

    # init
    p = sub.add_parser('init', help='Create or migrate DB schema')
    p.add_argument('--create-views', action='store_true',
                   help='Create materialized views and indexes (run once after init; required before ytac refresh)')
    p.set_defaults(func=_cmd_init)

    # fetch
    p = sub.add_parser('fetch', help='Discover new videos (flat extraction, no per-video metadata)')
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Limit to this channel or playlist URL')
    _add_force(p)
    _add_shard(p)
    p.set_defaults(func=_cmd_fetch)

    # sync
    p = sub.add_parser('sync', help='Fetch + enrich video metadata',
                       formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_SYNC_EPILOG)
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Limit to this channel or playlist URL')
    _add_force(p)
    _add_shard(p)
    p.set_defaults(func=_cmd_sync)

    # refresh
    p = sub.add_parser('refresh', help='Refresh materialized DB views (views must exist: ytac init --create-views)')
    p.set_defaults(func=_cmd_refresh)

    # proxies
    p = sub.add_parser('proxies', help='Show bytes and attempts per proxy this billing cycle')
    p.set_defaults(func=_cmd_proxies)

    # channel
    p_ch = sub.add_parser('channel', help='Channel management')
    ch_sub = p_ch.add_subparsers(dest='channel_command', metavar='subcommand')

    p = ch_sub.add_parser('add', help='Start tracking a channel or playlist',
                          formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_CHANNEL_ADD_EPILOG)
    p.add_argument('url', metavar='URL')
    p.add_argument('--delta', metavar='DAYS', type=int, default=5,
                   help='Sync interval in days (default: 5)')
    p.add_argument('--archive', choices=['all', 'top', 'latest', 'none'], default='none',
                   help='Archive level of the added channel (default: none; not for one added as deleted)')
    p.add_argument('--sync', action='store_true',
                   help='Then sync the added channel now (not one added as deleted)')
    p.set_defaults(func=_cmd_channel_add)

    p = ch_sub.add_parser('remove', help='Stop tracking; cascade-deletes orphaned videos')
    p.add_argument('url', metavar='URL')
    p.set_defaults(func=_cmd_channel_remove)

    p = ch_sub.add_parser('enable', help='Re-enable a disabled channel')
    p.add_argument('url', metavar='URL')
    p.set_defaults(func=_cmd_channel_enable)

    p = ch_sub.add_parser('disable', help='Pause syncing without removing')
    p.add_argument('url', metavar='URL')
    p.set_defaults(func=_cmd_channel_disable)

    p = ch_sub.add_parser('hide', help='Hide all its videos, stop sync and Wayback search')
    p.add_argument('url', metavar='URL')
    p.add_argument('--channel-too', action='store_true', help='Also hide the channel itself')
    p.set_defaults(func=_cmd_channel_hide)

    p = ch_sub.add_parser('unhide', help='Show all its videos and the channel; sync again unless deleted')
    p.add_argument('url', metavar='URL')
    p.set_defaults(func=_cmd_channel_unhide)

    p = ch_sub.add_parser('status', help='Show channels with saved/total video counts')
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Filter to channels matching this URL')
    p.add_argument('--brief', action='store_true', default=False,
                   help='Print one URL per line instead of full detail')
    _add_source_filters(p)
    p.set_defaults(func=_cmd_channel_status)

    p = ch_sub.add_parser('set', help='Update channel settings')
    p.add_argument('url', metavar='URL')
    p.add_argument('--archive', choices=['all', 'top', 'latest', 'none'], default=None,
                   help='Set archive level')
    p.add_argument('--delta', metavar='DAYS', type=int, default=None,
                   help='Update sync interval in days')
    p.add_argument('--deleted', nargs='?', const='today', default=None, metavar='YYYY-MM-DD',
                   help='Mark channel as terminated on YouTube (disables it, clears its archive level, '
                        'marks its videos deleted); date is optional, defaults to today (UTC)')
    p.add_argument('--no-deleted', action='store_true',
                   help='Undo --deleted: re-enable the channel and undelete the videos deleted with it')
    p.add_argument('--views', metavar='N', type=int, default=None,
                   help="Set the channel's view count (deleted channels only)")
    p.add_argument('--subs', metavar='N', type=int, default=None,
                   help="Set the channel's subscriber count (deleted channels only)")
    p.set_defaults(func=_cmd_channel_set)

    # wayback
    p_wb = sub.add_parser('wayback', help='Wayback Machine',
                          description='Wayback Machine. Examples: ytac wayback sync --help, ytac wayback dates --help')
    wb_sub = p_wb.add_subparsers(dest='wayback_command', metavar='subcommand')

    p = wb_sub.add_parser('sync', help='Add the videos ytac lacks and the Wayback Machine knows, for due channels',
                          formatter_class=argparse.RawDescriptionHelpFormatter,
                          description=_WAYBACK_SYNC_DESCRIPTION, epilog=_WAYBACK_SYNC_EPILOG)
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Only this channel (URL or ID), due or not')
    p.add_argument('--shard', choices=sources.SHARDS, default=None, metavar='A|Q|g|w',
                   help='Only channels whose ID ends with this character')
    p.add_argument('--popular', action='store_true',
                   help="With URL: only the videos on up to 40 of the channel's archived 'most popular' pages (for a "
                        'very large channel); the channel is then not due for a year')
    p.add_argument('--fill', action='store_true',
                   help='With URL: only fill empty view counts and dates of its archived deleted videos')
    p.set_defaults(func=_cmd_wayback_sync)

    p = wb_sub.add_parser('dates', help='Date when a removed channel disappeared, from its archived pages',
                          formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_WAYBACK_DATES_EPILOG)
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Only this removed channel (URL or ID), again if it was dated; default: every removed '
                        'channel with no alive_last')
    p.set_defaults(func=_cmd_wayback_dates)

    # filmot
    p_fm = sub.add_parser('filmot', help='Filmot (filmot.com)', description='Filmot. Example: ytac filmot sync --help')
    fm_sub = p_fm.add_subparsers(dest='filmot_command', metavar='subcommand')
    p = fm_sub.add_parser('sync', help='Add the videos Filmot knows of removed channels',
                          description='Ask Filmot about removed channels not asked yet (those added already removed first, then '
                                      'fewest videos), store the '
                                      'answers and add their videos as deleted. Costs Filmot credits; stops cleanly '
                                      'when they run out. Needs YTAC_FILMOT_API_KEY.')
    p.add_argument('url', metavar='URL', nargs='?', default=None, help='Only this channel (URL or ID)')
    p.add_argument('--limit', metavar='N', type=int, default=None, help='At most N channels')
    p.add_argument('--max-credits', metavar='N', type=int, default=None, help='Spend at most N credits')
    p.add_argument('--max-videos', metavar='N', type=int, default=filmot.MAX_VIDEOS,
                   help='At most the newest N videos of a channel, which is then done (default: %(default)s)')
    p.set_defaults(func=_cmd_filmot_sync)

    # video
    p_vid = sub.add_parser('video', help='Video inspection (find/search moved to ytac-archive)')
    vid_sub = p_vid.add_subparsers(dest='video_command', metavar='subcommand')

    p = vid_sub.add_parser('list', help='List videos')
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Filter by channel URL or match a specific video URL')
    p.set_defaults(func=_cmd_video_list)

    p = vid_sub.add_parser('parents', help='List channels that contain a given video')
    p.add_argument('url', metavar='VIDEO_URL', help='YouTube video URL, e.g. https://www.youtube.com/watch?v=dQw4w9WgXcQ')
    p.set_defaults(func=_cmd_video_parents)

    p = vid_sub.add_parser('refresh', help='Fetch metadata again for chosen videos (as yt-syncac findsync -sr -r)')
    p.add_argument('ids', metavar='ID', nargs='*', default=[],
                   help='Video IDs or YouTube URLs')
    p.add_argument('--file', metavar='FILE', default=None,
                   help='File of video IDs or URLs, one per line (# comments allowed)')
    p.add_argument('--search', metavar='TEXT', default=None,
                   help='Also every video whose title, description or tags contain TEXT')
    p.add_argument('--limit', metavar='N', type=int, default=None,
                   help='Refresh at most N videos')
    p.set_defaults(func=_cmd_video_refresh)

    # maint
    p_maint = sub.add_parser('maint', help='Scheduled maintenance tasks')
    maint_sub = p_maint.add_subparsers(dest='maint_command', metavar='domain')

    p = maint_sub.add_parser('yt', help='Check channels still exist and refresh due ones via YouTube Data API v3')
    _add_force(p)
    _add_shard(p)
    p.set_defaults(func=_cmd_maint_yt)

    p = maint_sub.add_parser('live', help='Refresh live/upcoming videos via the Data API (as yt-syncac checklive)')
    p.add_argument('url', metavar='URL', nargs='?', default=None,
                   help='Only videos of this channel or playlist (URL or bare ID)')
    _add_shard(p)
    p.add_argument('--limit', metavar='N', type=int, default=5000,
                   help='Max videos to check per run (default: 5000)')
    p.set_defaults(func=_cmd_maint_live)

    p = maint_sub.add_parser('dates', help='Fill missing upload dates of live videos via the Data API',
                             formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_MAINT_DATES_EPILOG)
    p.add_argument('--limit', metavar='N', type=int, default=None,
                   help='Look up at most N videos (default: all)')
    p.set_defaults(func=_cmd_maint_dates)

    p = maint_sub.add_parser('status', help='Show per-source maintenance dates')
    p.add_argument('--never-yt', action='store_true', default=False,
                   help='Show sources never enriched via YouTube API')
    p.add_argument('--before-yt', metavar='DATE', type=date.fromisoformat, default=None,
                   help='Show sources with yt maint before DATE (YYYY-MM-DD)')
    p.add_argument('--never-ia', action='store_true', default=False,
                   help='Show sources never synced to Internet Archive')
    p.add_argument('--before-ia', metavar='DATE', type=date.fromisoformat, default=None,
                   help='Show sources with ia maint before DATE (YYYY-MM-DD)')
    p.add_argument('--never-ac', action='store_true', default=False,
                   help='Show sources never synced to altCensored')
    p.add_argument('--before-ac', metavar='DATE', type=date.fromisoformat, default=None,
                   help='Show sources with ac maint before DATE (YYYY-MM-DD)')
    p.set_defaults(func=_cmd_maint_status)

    if len(sys.argv) == 1:
        root.print_help()
        sys.exit(0)

    if '?' in sys.argv:
        sys.argv[sys.argv.index('?')] = '--help'

    args = root.parse_args()

    if not hasattr(args, 'func'):
        group_parsers = {
            'channel': p_ch,
            'filmot': p_fm,
            'video': p_vid,
            'maint': p_maint,
        }
        group_parsers.get(args.command, root).print_help()
        sys.exit(0)

    try:
        args.func(args)
    except sync.SourceBatchError as e:
        _error(str(e))
