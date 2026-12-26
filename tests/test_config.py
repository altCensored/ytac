import importlib
from datetime import timedelta


def _reload_config(monkeypatch, env):
    import ytac.config as cfg_mod
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    importlib.reload(cfg_mod)
    return cfg_mod


class TestConfigDefaults:
    def test_live_check_days_default(self, monkeypatch):
        monkeypatch.delenv('YTAC_LIVE_CHECK_DAYS', raising=False)
        cfg = _reload_config(monkeypatch, {})
        assert cfg.LIVE_CHECK_DAYS == 3

    def test_maint_interval_default(self, monkeypatch):
        monkeypatch.delenv('YTAC_MAINT_INTERVAL', raising=False)
        cfg = _reload_config(monkeypatch, {})
        assert cfg.MAINT_INTERVAL == timedelta(days=30)


class TestConfigEnvOverride:
    def test_live_check_days_override(self, monkeypatch):
        cfg = _reload_config(monkeypatch, {'YTAC_LIVE_CHECK_DAYS': '7'})
        assert cfg.LIVE_CHECK_DAYS == 7

    def test_maint_interval_override(self, monkeypatch):
        cfg = _reload_config(monkeypatch, {'YTAC_MAINT_INTERVAL': '7'})
        assert cfg.MAINT_INTERVAL == timedelta(days=7)

    def test_database_url_from_env(self, monkeypatch):
        cfg = _reload_config(monkeypatch, {'YTAC_DATABASE_URL': 'postgresql://test/db'})
        assert cfg.DATABASE_URL == 'postgresql://test/db'

    def test_database_url_none_when_unset(self, monkeypatch):
        monkeypatch.delenv('YTAC_DATABASE_URL', raising=False)
        cfg = _reload_config(monkeypatch, {})
        assert cfg.DATABASE_URL is None


class TestCsvList:
    def test_default_used_when_unset(self, monkeypatch):
        for name in ('YTAC_SOURCE_PLAYER_CLIENT', 'YTAC_VIDEO_PLAYER_CLIENT', 'YTAC_UPLOAD_PLAYER_CLIENT'):
            monkeypatch.delenv(name, raising=False)
        cfg = _reload_config(monkeypatch, {})
        assert cfg.SOURCE_PLAYER_CLIENT == ['default', 'web_safari', 'mweb']
        assert cfg.VIDEO_PLAYER_CLIENT == ['default', 'web_safari', 'mweb']
        assert cfg.UPLOAD_PLAYER_CLIENT == ['default', 'web_safari', 'mweb']
        assert cfg.PO_TOKEN is None

    def test_per_job_defaults_match_yt_syncac(self, monkeypatch):
        for kind in ('SOURCE', 'VIDEO'):
            for name in ('PROXY', 'COOKIES', 'SLEEP_INTERVAL', 'MAX_SLEEP_INTERVAL', 'SLEEP_INTERVAL_REQUESTS'):
                monkeypatch.delenv(f'YTAC_{kind}_{name}', raising=False)
        cfg = _reload_config(monkeypatch, {})
        for kind in ('SOURCE', 'VIDEO'):
            assert getattr(cfg, f'{kind}_PROXY') is None and getattr(cfg, f'{kind}_COOKIES') is None
            assert (getattr(cfg, f'{kind}_SLEEP_INTERVAL'), getattr(cfg, f'{kind}_MAX_SLEEP_INTERVAL'),
                    getattr(cfg, f'{kind}_SLEEP_INTERVAL_REQUESTS')) == (3, 10, 1)

    def test_env_overrides(self, monkeypatch):
        cfg = _reload_config(monkeypatch, {'YTAC_VIDEO_PLAYER_CLIENT': 'web, tv', 'YTAC_PO_TOKEN': 'a+b'})
        assert cfg.VIDEO_PLAYER_CLIENT == ['web', 'tv']
        assert cfg.PO_TOKEN == ['a+b']


def test_proxy_pool_defaults_and_parsing(monkeypatch):
    cfg = _reload_config(monkeypatch, {})
    assert (cfg.PROXY_POOL, cfg.PROXY_CYCLE_DAY) == ([], 9)
    cfg = _reload_config(monkeypatch, {'YTAC_PROXY_POOL': 'http://a:1, http://b:2', 'YTAC_PROXY_CYCLE_DAY': '15'})
    assert (cfg.PROXY_POOL, cfg.PROXY_CYCLE_DAY) == (['http://a:1', 'http://b:2'], 15)
    monkeypatch.delenv('YTAC_PROXY_POOL')  # config is reloaded in place: leave it as the other tests expect
    monkeypatch.delenv('YTAC_PROXY_CYCLE_DAY')
    importlib.reload(cfg)
