import os
import re
from datetime import datetime, timezone

from ytac import db, ytdl

HOSTNAME = os.uname().nodename

_URL_USERINFO_RE = re.compile(r'(?<=://)[^/@\s]+@')


def redact(text):
    """Mask user:password in URLs, e.g. http://user:pass@host -> http://***@host."""
    return _URL_USERINFO_RE.sub('***@', text) if text else text


def log_attempt(session, video, *, destination, outcome, job, started_at, error_code=None,
                error_detail=None, skip_reason=None, ia_user=None, proxy=None, uploaded_bytes=None):
    """Write one upload_attempt row and commit (as yt-syncac's _log_attempt).
    Returns error_code or skip_reason."""
    session.add(db.UploadAttempt(
        extractor_id=video.extractor_data,
        destination=destination,
        outcome=outcome,
        error_code=error_code,
        error_detail=ytdl.strip_ansi(error_detail) if error_detail else None,
        skip_reason=skip_reason,
        job=job,
        ia_user=ia_user,
        actual_proxy=redact(proxy),
        started_at=started_at,
        finished_at=datetime.now(timezone.utc),
        video_duration=video.duration,
        video_filesize=video.filesize_approx,
        hostname=HOSTNAME,
        uploaded_bytes=uploaded_bytes,
    ))
    session.commit()
    return error_code or skip_reason
