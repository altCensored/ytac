"""Does a YouTube channel or playlist still exist? One keyless InnerTube `browse` call.

InnerTube is the API YouTube's web client (and yt-dlp) use. For a removed channel or playlist it
answers with YouTube's own alert ("This channel was removed because it violated our Community
Guidelines…", "This channel does not exist.", "The playlist does not exist."); for a live one,
the channel title (or, for a playlist, a header without an alert). Checked 2026-10-29 on 8
deleted and 5 live channels and on playlists. It replaces the RSS feed check: RSS now answers
404 or 500 for live channels too.

Only alerts that say the source was removed count as gone (_GONE). Others, notably "This
channel is not available.", which a live channel can get (UCkBKczhvyTDI1WqCjJbaOTw, 2026-10-29,
found by the yt-syncac session) and yt-dlp shows for transient failures, are unknown.

InnerTube is unofficial, so anything unexpected is reported as unknown (None), which callers
treat as "exists": a format change stops deletions instead of causing false ones. The live
test (tests/live) catches such a change.
"""
import re

import requests


_URL = 'https://www.youtube.com/youtubei/v1/browse?prettyPrint=false'
# a WEB client version YouTube accepts; if browse stops answering, update it
_CLIENT = {'clientName': 'WEB', 'clientVersion': '2.20251020.00.00', 'hl': 'en', 'gl': 'US'}
# alerts meaning the channel or playlist is gone; anything else (e.g. "not available") is unknown
_GONE = re.compile(r'has been terminated|was removed|does not exist', re.IGNORECASE)


def browse_id(extractor_data):
    """InnerTube browseId: the UC… ID for a channel, VL + ID for a playlist."""
    return extractor_data if extractor_data.startswith('UC') else f'VL{extractor_data}'


def _text(node):
    return node.get('simpleText') or ''.join(run.get('text', '') for run in node.get('runs', []))


def browse_status(extractor_data, timeout=15):
    """('live', title), ('gone', YouTube's alert text) or (None, detail) when unsure."""
    try:
        resp = requests.post(
            _URL, json={'context': {'client': _CLIENT}, 'browseId': browse_id(extractor_data)},
            timeout=timeout,
        )
    except requests.RequestException as e:
        return None, f'request failed: {type(e).__name__}'
    if resp.status_code != 200:
        return None, f'HTTP {resp.status_code}'
    try:
        data = resp.json()
    except ValueError:
        return None, 'not JSON'
    alert = ' '.join(
        _text(a.get('alertRenderer', {}).get('text', {})) for a in data.get('alerts', [])
    ).strip()
    title = data.get('metadata', {}).get('channelMetadataRenderer', {}).get('title', '')
    if alert and not title:
        if _GONE.search(alert):
            return 'gone', alert
        return None, f'alert: {alert}'
    if title or (data.get('header') and not alert):
        return 'live', title
    return None, 'no title, header or alert'
