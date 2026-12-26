import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from ytac import config, db, ytdl


class YtacBase:
    def log(self, msg):
        sys.stderr.write(msg + '\n')

    def warn(self, msg):
        sys.stderr.write(msg + '\n')

    def __init__(self, path, params=None, video_params=None):
        self.engine = create_engine(path)
        db.Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        # ytdl: channel/playlist listings; ytdl_video: per-video metadata (own player clients)
        self.ytdl = ytdl.YoutubeDL(params or {})
        self.ytdl_video = ytdl.YoutubeDL(video_params) if video_params is not None else self.ytdl
        self.yt_api_key = config.YT_API_KEY
        self.maint_check_interval = config.MAINT_INTERVAL
        self.live_check_days = config.LIVE_CHECK_DAYS

    def _get_config(self, key):
        return self.session.execute(
            select(db.Config).where(db.Config.id == key)
        ).scalar_one_or_none()

    def _set_config(self, key, value):
        self.session.merge(db.Config(id=key, value=value))
        self.session.commit()
