import os
from datetime import timedelta

DATABASE_URL = os.environ.get('YTAC_DATABASE_URL')


def csv_list(name, default=None):
    """Comma-separated env var as a list; unset or empty gives the default (split the same way)."""
    raw = os.environ.get(name) or default
    return [x.strip() for x in raw.split(',') if x.strip()] if raw else None


def _int(name, default):
    return int(os.environ.get(name) or default)


# yt-dlp settings per job, same names and defaults as yt-syncac's YTS_* (YTAC_ instead of YTS_).
# source: channel/playlist listings; video: per-video metadata; upload: downloads for
# ytac-archive. Unset proxy/cookies = none; unset upload player client = yt-dlp's own defaults.
PO_TOKEN = csv_list('YTAC_PO_TOKEN')

# Shared proxy pool: used by every job without its own YTAC_<JOB>_PROXY. The cycle day is the day
# of the month the proxy subscription renews.
PROXY_POOL = csv_list('YTAC_PROXY_POOL') or []
PROXY_CYCLE_DAY = _int('YTAC_PROXY_CYCLE_DAY', 9)

SOURCE_PROXY = os.environ.get('YTAC_SOURCE_PROXY') or None
SOURCE_COOKIES = os.environ.get('YTAC_SOURCE_COOKIES') or None
SOURCE_SLEEP_INTERVAL = _int('YTAC_SOURCE_SLEEP_INTERVAL', 3)
SOURCE_MAX_SLEEP_INTERVAL = _int('YTAC_SOURCE_MAX_SLEEP_INTERVAL', 10)
SOURCE_SLEEP_INTERVAL_REQUESTS = _int('YTAC_SOURCE_SLEEP_INTERVAL_REQUESTS', 1)
SOURCE_PLAYER_CLIENT = csv_list('YTAC_SOURCE_PLAYER_CLIENT', 'default,web_safari,mweb')

VIDEO_PROXY = os.environ.get('YTAC_VIDEO_PROXY') or None
VIDEO_COOKIES = os.environ.get('YTAC_VIDEO_COOKIES') or None
VIDEO_SLEEP_INTERVAL = _int('YTAC_VIDEO_SLEEP_INTERVAL', 3)
VIDEO_MAX_SLEEP_INTERVAL = _int('YTAC_VIDEO_MAX_SLEEP_INTERVAL', 10)
VIDEO_SLEEP_INTERVAL_REQUESTS = _int('YTAC_VIDEO_SLEEP_INTERVAL_REQUESTS', 1)
VIDEO_PLAYER_CLIENT = csv_list('YTAC_VIDEO_PLAYER_CLIENT', 'default,web_safari,mweb')

UPLOAD_PROXY = os.environ.get('YTAC_UPLOAD_PROXY') or None
UPLOAD_COOKIES = os.environ.get('YTAC_UPLOAD_COOKIES') or None
UPLOAD_PLAYER_CLIENT = csv_list('YTAC_UPLOAD_PLAYER_CLIENT', 'default,web_safari,mweb')

# pause before each per-video yt-dlp fetch, as yt-syncac's YTS_YDL_RL/RH: yt-dlp's own
# sleep_interval only applies to downloads, so metadata fetches would otherwise run back to back
YDL_RL = _int('YTAC_YDL_RL', 2)
YDL_RH = _int('YTAC_YDL_RH', 5)

YT_API_KEY = os.environ.get('YTAC_YT_API_KEY')
FILMOT_API_KEY = os.environ.get('YTAC_FILMOT_API_KEY')

MAINT_INTERVAL = timedelta(days=int(os.environ.get('YTAC_MAINT_INTERVAL', '30')))
LIVE_CHECK_DAYS = int(os.environ.get('YTAC_LIVE_CHECK_DAYS', '3'))
