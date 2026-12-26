import pytest
from ytac.ytdl import (
    clean_yt_msg, strip_ansi, video_url, yt_error_code, youtube_extractor_args, ytdl_params,
    YoutubeDL,
)


class TestStripAnsi:
    def test_removes_color_codes(self):
        assert strip_ansi('\x1b[91mred\x1b[0m') == 'red'

    def test_removes_bold(self):
        assert strip_ansi('\x1b[1mbold\x1b[0m') == 'bold'

    def test_passthrough_plain(self):
        assert strip_ansi('plain text') == 'plain text'

    def test_empty_string(self):
        assert strip_ansi('') == ''

    def test_multiple_codes(self):
        assert strip_ansi('\x1b[1m\x1b[91merror\x1b[0m\x1b[0m') == 'error'


class TestYtErrorCode:
    """Same classification as yt-syncac's utils.yt_download_error."""

    def _code(self, msg):
        return yt_error_code(Exception(msg))

    @pytest.mark.parametrize('msg, code', [
        ('Video unavailable', 'YTDeleted'),
        ('This video has been removed by the uploader', 'YTDeleted'),
        ('Private video. Sign in if you have access', 'YTDeleted'),
        ('The uploader has not made this video available in your country', 'YTDeleted'),
        ('Offline.', 'YTDeleted'),
        ('Join this channel to get access to members-only content', 'YTMembersOnly'),
        ('Sign in to confirm your age. This video may be inappropriate for some users.', 'YTAgeRestricted'),
        ('This video is age-restricted and is requiring account age-verification', 'YTAgeVerifyRequired'),
        ('This live event will begin in 2 days.', 'YTLiveEvent'),
        ('Premieres in 23 hours', 'YTLiveEvent'),
        ('ERROR: [youtube] Ls5C3wSgSSQ: This live stream recording is not available.', 'YTLiveEvent'),
        ('HTTP Error 403: Forbidden', 'YTForbidden'),
        ('HTTP Error 429: Too Many Requests', 'YTRateLimit'),
        ("ERROR: [youtube] x: Video unavailable. This content isn't available, try again later. "
         'Your account has been rate-limited by YouTube for up to an hour.', 'YTRateLimit'),
        ('The current session has been rate-limited by YouTube', 'YTRateLimit'),
        ('Connection timed out', 'YTDownloadError'),
        ('\x1b[91mVideo unavailable\x1b[0m', 'YTDeleted'),
    ])
    def test_codes(self, msg, code):
        assert self._code(msg) == code


class TestCleanYtMsg:
    def test_strips_ansi_and_prefix(self):
        raw = '\x1b[0;31mERROR:\x1b[0m [youtube] xG5TiS6qVOU: This video has been removed.'
        assert clean_yt_msg(raw) == 'This video has been removed.'

    def test_no_prefix(self):
        assert clean_yt_msg(' plain ') == 'plain'


class TestVideoUrl:
    def test_youtube_video(self):
        assert video_url('dQw4w9WgXcQ') == 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'


class TestGetDataFromInfo:
    def test_returns_id(self):
        assert YoutubeDL.get_data_from_info({'id': 'UCabc123'}) == 'UCabc123'


class TestYoutubeExtractorArgs:
    def test_defaults_omit_unset(self):
        args = youtube_extractor_args()
        assert args['youtube'] == {}
        assert args['youtubepot-bgutilscript'] == {'server_home': ['/nonexistent-bgutil-script-disabled']}

    def test_player_client_and_po_token(self):
        args = youtube_extractor_args(['default', '-ios'], ['web.gvs+TOKEN'])
        assert args['youtube'] == {'player_client': ['default', '-ios'], 'po_token': ['web.gvs+TOKEN']}


class TestYtdlParams:
    def test_source_and_video_differ_per_env(self, monkeypatch):
        from ytac import config
        monkeypatch.setattr(config, 'SOURCE_PROXY', None)
        monkeypatch.setattr(config, 'VIDEO_PROXY', 'http://video-proxy:1')
        monkeypatch.setattr(config, 'VIDEO_COOKIES', '/c/video.txt')
        monkeypatch.setattr(config, 'SOURCE_SLEEP_INTERVAL', 3)
        monkeypatch.setattr(config, 'VIDEO_SLEEP_INTERVAL', 7)
        src, vid = ytdl_params('source'), ytdl_params('video')
        assert src['extract_flat'] == 'in_playlist' and 'extract_flat' not in vid
        assert 'proxy' not in src and 'cookiefile' not in src
        assert (vid['proxy'], vid['cookiefile']) == ('http://video-proxy:1', '/c/video.txt')
        assert (src['sleep_interval'], vid['sleep_interval']) == (3, 7)
        assert 'youtubepot-bgutilscript' in src['extractor_args']

    def test_cli_flags_override_both(self, monkeypatch):
        from ytac import config
        monkeypatch.setattr(config, 'VIDEO_PROXY', 'http://video-proxy:1')
        for kind in ('source', 'video'):
            p = ytdl_params(kind, cookies='/c/cli.txt', proxy='http://cli:2', netrc=True)
            assert (p['cookiefile'], p['proxy'], p['usenetrc']) == ('/c/cli.txt', 'http://cli:2', True)

    def test_quiet_unless_verbose(self):
        assert ytdl_params('video')['quiet'] is True
        assert ytdl_params('video', verbose=True)['quiet'] is False

    def test_verbose_never_enables_ytdlp_debug_output(self):
        # yt-dlp's debug header prints the proxy URL, password included
        assert 'verbose' not in ytdl_params('source', proxy='http://u:p@h:1', verbose=True)
