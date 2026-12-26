import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from datetime import datetime

_BASE = 'https://www.googleapis.com/youtube/v3'
_BATCH_SIZE = 50


def _get_json(url):
    """Parsed JSON at url, retrying server and network errors; the last error is raised."""
    for wait in (2, 8, 30, None):
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                return json.load(resp)
        except (OSError, http.client.HTTPException) as e:
            if wait is None or getattr(e, 'code', 500) < 500:
                raise
            time.sleep(wait)


def channel_batch(channel_ids, api_key):
    """Fetch snippet+statistics for up to 50 YouTube channel IDs.

    Returns {channel_id: api_item} for channels found; absent IDs are omitted.
    Raises urllib.error.HTTPError on API errors (e.g. 403 invalid key).
    """
    params = urllib.parse.urlencode({
        'part': 'snippet,statistics',
        'id': ','.join(channel_ids[:_BATCH_SIZE]),
        'maxResults': _BATCH_SIZE,
        'key': api_key,
    })
    data = _get_json(f'{_BASE}/channels?{params}')
    return {item['id']: item for item in data.get('items', [])}


def apply_channel_metadata(source, item):
    """Apply a YouTube Data API channel item to a Source row."""
    snippet = item.get('snippet', {})
    stats = item.get('statistics', {})
    published = snippet.get('publishedAt')
    if published:
        source.published_at = datetime.fromisoformat(published.replace('Z', '+00:00')).date()
    default_thumb = snippet.get('thumbnails', {}).get('default', {}).get('url')
    if default_thumb:
        source.thumbnail_ytapi = re.sub(r'=s\d+', '=s250', default_thumb)
    vc = stats.get('viewCount')
    if vc is not None:
        source.view_count = int(vc)
    vpc = stats.get('videoCount')
    if vpc is not None:
        source.video_count = int(vpc)
    sc = stats.get('subscriberCount')
    if sc is not None:
        source.channel_follower_count = int(sc)


def playlist_batch(playlist_ids, api_key):
    """Fetch snippet+contentDetails for up to 50 YouTube playlist IDs.

    Returns {playlist_id: api_item} for playlists found; absent IDs are omitted.
    Raises urllib.error.HTTPError on API errors (e.g. 403 invalid key).
    """
    params = urllib.parse.urlencode({
        'part': 'snippet,contentDetails',
        'id': ','.join(playlist_ids[:_BATCH_SIZE]),
        'maxResults': _BATCH_SIZE,
        'key': api_key,
    })
    data = _get_json(f'{_BASE}/playlists?{params}')
    return {item['id']: item for item in data.get('items', [])}


def apply_playlist_metadata(source, item):
    """Apply a YouTube Data API playlist item to a Source row."""
    snippet = item.get('snippet', {})
    details = item.get('contentDetails', {})
    published = snippet.get('publishedAt')
    if published:
        source.published_at = datetime.fromisoformat(published.replace('Z', '+00:00')).date()
    default_thumb = snippet.get('thumbnails', {}).get('default', {}).get('url')
    if default_thumb:
        source.thumbnail_ytapi = re.sub(r'=s\d+', '=s250', default_thumb)
    ic = details.get('itemCount')
    if ic is not None:
        source.video_count = int(ic)


def video_batch(video_ids, api_key):
    """Fetch snippet+liveStreamingDetails for up to 50 YouTube video IDs (1 quota unit).

    Returns {video_id: api_item} for videos found; absent IDs (deleted, private) are omitted.
    Raises urllib.error.HTTPError on API errors (e.g. 403 invalid key).
    """
    params = urllib.parse.urlencode({
        'part': 'snippet,liveStreamingDetails',
        'id': ','.join(video_ids[:_BATCH_SIZE]),
        'maxResults': _BATCH_SIZE,
        'key': api_key,
    })
    data = _get_json(f'{_BASE}/videos?{params}')
    return {item['id']: item for item in data.get('items', [])}


def live_status(item):
    """A video's live_status from a Data API video item, as yt-syncac's _map_live_status."""
    broadcast = item.get('snippet', {}).get('liveBroadcastContent')  # live|upcoming|none
    details = item.get('liveStreamingDetails')
    if broadcast == 'upcoming':
        return 'is_upcoming'
    if broadcast == 'live':
        return 'is_live'
    if details and details.get('actualEndTime'):
        return 'was_live'  # stream ended: an archivable VOD
    if details:
        return 'post_live'  # stream details but not ended yet (processing)
    return 'not_live'
