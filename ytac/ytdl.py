import re

import yt_dlp

from ytac import config, proxies


# YouTube error classification, as yt-syncac's utils.yt_download_error. The phrase lists are
# yt-syncac's (case-sensitive except the age signals). Age gates are a backoff, not deletion.
_YT_UNAVAILABLE = ('unavailable', 'Private', 'removed', 'country', 'video is not available', 'Offline')
_YT_MEMBERS = ('Join this channel', "channel's members")
_YT_AGE = ('age-restricted', 'age_verification_required', 'confirm your age', 'inappropriate', 'age-gated')
# 'live stream recording is not available': an ended stream whose recording YouTube doesn't serve
# (yet); treated as a live event so it waits, and is marked deleted after 30 days
_YT_LIVE = ('live event', 'Premieres in', 'live stream recording is not available')

# matched before everything else: the rate-limit text also says 'Video unavailable', which alone
# means deleted. Lower-case, compared against the lower-cased message.
_YT_RATE_LIMIT = ('try again later', 'rate-limited')

YT_DELETED_CODES = frozenset(('YTDeleted', 'YTMembersOnly'))
YT_AGE_CODES = frozenset(('YTAgeRestricted', 'YTAgeVerifyRequired'))


def strip_ansi(s):
    return re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', s)


def clean_yt_msg(msg):
    """yt-dlp error text without colour codes and the 'ERROR: [youtube] <id>:' prefix."""
    msg = strip_ansi(msg)
    parts = msg.split(': ', 2)
    return parts[2].strip() if len(parts) >= 3 else msg.strip()


def yt_error_code(exc):
    """Classify a yt-dlp error into a YT* upload_attempt error_code (pure; no side effects)."""
    msg = strip_ansi(str(exc))
    if any(s in msg.lower() for s in _YT_RATE_LIMIT):
        return 'YTRateLimit'
    if any(s in msg.lower() for s in _YT_AGE):
        if 'requiring account age-verification' in msg.lower():
            return 'YTAgeVerifyRequired'
        return 'YTAgeRestricted'
    code = 'YTDownloadError'
    if any(s in msg for s in _YT_MEMBERS):
        code = 'YTMembersOnly'
    if any(s in msg for s in _YT_UNAVAILABLE):
        code = 'YTDeleted'
    if any(s in msg for s in _YT_LIVE):
        code = 'YTLiveEvent'
    if code == 'YTDownloadError':
        if 'HTTP Error 403' in msg:
            code = 'YTForbidden'
        elif 'HTTP Error 429' in msg:
            code = 'YTRateLimit'
    return code


_SOURCE_PERMANENT_ERRORS = (
    'terminated',
    'removed',
    'unavailable',
    'private',
    'does not exist',
    'is not a youtube',
    'no video formats',
    'does not have a',
)

_SOURCE_CHANNEL_EXISTS_ERRORS = (
    'does not have a',
)


def is_transient_source_error(exc):
    """True if the error may be temporary and worth retrying."""
    if not isinstance(exc, yt_dlp.DownloadError):
        return True
    return not any(kw in strip_ansi(str(exc)).lower() for kw in _SOURCE_PERMANENT_ERRORS)


def is_channel_exists_error(exc):
    """True if the channel exists but has no fetchable content tab — do not mark deleted."""
    if not isinstance(exc, yt_dlp.DownloadError):
        return False
    return any(kw in strip_ansi(str(exc)).lower() for kw in _SOURCE_CHANNEL_EXISTS_ERRORS)


def youtube_extractor_args(player_client=None, po_token=None):
    """yt-dlp extractor_args (as yt-syncac's youtube_extractor_args).

    player_client None leaves yt-dlp's default clients; po_token is omitted when unset.
    PO tokens come from the bgutil HTTP server; the bgutil script provider is pointed at a
    missing path so yt-dlp never spawns deno for its slow availability check (yt-syncac 414084f).
    """
    youtube = {}
    if po_token:
        youtube['po_token'] = po_token
    if player_client:
        youtube['player_client'] = player_client
    return {
        'youtube': youtube,
        'youtubepot-bgutilscript': {'server_home': ['/nonexistent-bgutil-script-disabled']},
    }


def ytdl_params(kind, cookies=None, proxy=None, netrc=False, verbose=False):
    """yt-dlp params for kind 'source' (channel/playlist listings) or 'video' (per-video
    metadata), from YTAC_SOURCE_* / YTAC_VIDEO_*, as yt-syncac's ytdl / ytdl2 instances.
    cookies/proxy passed here (CLI flags) override the env for a one-off run.

    verbose turns off quiet, so yt-dlp prints each request. Never set yt-dlp's own 'verbose'
    param: its debug header prints the proxy URL with the password."""
    prefix = {'source': 'SOURCE', 'video': 'VIDEO'}[kind]
    setting = lambda name: getattr(config, f'{prefix}_{name}')
    params = {
        'logtostderr': True,
        'quiet': not verbose,
        'sleep_interval': setting('SLEEP_INTERVAL'),
        'max_sleep_interval': setting('MAX_SLEEP_INTERVAL'),
        'sleep_interval_requests': setting('SLEEP_INTERVAL_REQUESTS'),
        'extractor_args': youtube_extractor_args(setting('PLAYER_CLIENT'), config.PO_TOKEN),
    }
    if kind == 'source':
        params['extract_flat'] = 'in_playlist'
    cookiefile = cookies or setting('COOKIES')
    if cookiefile:
        params['cookiefile'] = cookiefile
    proxy = proxy or setting('PROXY') or proxies.choose()
    if proxy:
        params['proxy'] = proxy
    if netrc:
        params['usenetrc'] = True
    return params


def video_url(extractor_data):
    return f'https://www.youtube.com/watch?v={extractor_data}'


class YoutubeDL(yt_dlp.YoutubeDL):

    def __init__(self, params=None, auto_init=True):
        super().__init__(params, auto_init)

    @staticmethod
    def get_data_from_info(info):
        return info['id']
