from datetime import datetime, timezone
from unittest.mock import MagicMock

from ytac import db
from ytac.attempts import log_attempt, redact


class TestRedact:
    def test_masks_userinfo(self):
        assert redact('http://user:pw@proxy:8080') == 'http://***@proxy:8080'

    def test_none(self):
        assert redact(None) is None


class TestLogAttempt:
    def test_writes_row_and_returns_code(self):
        session = MagicMock()
        video = MagicMock(extractor_data='dQw4w9WgXcQ', duration=60, filesize_approx=10)
        code = log_attempt(session, video, destination='yt', outcome='yt_fail', job='sync_video',
                           started_at=datetime.now(timezone.utc), error_code='YTDeleted',
                           error_detail='\x1b[91mERROR\x1b[0m: gone', proxy='http://u:p@h:1')
        row = session.add.call_args.args[0]
        assert isinstance(row, db.UploadAttempt)
        assert (code, row.error_detail, row.actual_proxy) == ('YTDeleted', 'ERROR: gone', 'http://***@h:1')
        session.commit.assert_called_once()
        assert row.uploaded_bytes is None

    def test_uploaded_bytes_reach_the_row(self):
        session = MagicMock()
        video = MagicMock(extractor_data='dQw4w9WgXcQ', duration=60, filesize_approx=10)
        log_attempt(session, video, destination='ac', outcome='success', job='upload',
                    started_at=datetime.now(timezone.utc), uploaded_bytes=1234)
        assert session.add.call_args.args[0].uploaded_bytes == 1234
