from sqlalchemy import (
    DDL,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    Interval,
    ForeignKey,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Session, foreign, relationship


class Base(DeclarativeBase):
    pass


class MvBase(DeclarativeBase):
    """Separate metadata base for materialized view ORM models.
    Not passed to Base.metadata.create_all() — views.create_all() handles creation."""
    pass


content_table = Table(
    'content', Base.metadata,
    Column('source_id', Integer, ForeignKey('source.id', ondelete='CASCADE'), nullable=False),
    Column('video_id', Integer, ForeignKey('video.id', ondelete='CASCADE'), nullable=False),
    PrimaryKeyConstraint('source_id', 'video_id'),
    Index('ix_content_video_source', 'video_id', 'source_id'),
)


class Video(Base):
    __tablename__ = 'video'

    id = Column(Integer, primary_key=True)
    extractor_data = Column(String, nullable=False)

    title = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    thumbnail_ytdlp = Column(String, nullable=True)
    thumbnail_ac = Column(String, nullable=True)

    tags = Column(JSONB, nullable=True)
    category = Column(String, nullable=True)
    view_count = Column(Integer, nullable=True)
    published = Column(Date, nullable=True)
    duration = Column(Integer, nullable=True)
    view_count_ac = Column(Integer, nullable=True)
    filesize_approx = Column(BigInteger, nullable=True)

    deleted_date = Column(Date, nullable=True)
    deleted_reason = Column(Text, nullable=True)

    live_status = Column(String, nullable=True)

    maint_yt_last = Column(Date, nullable=True)
    maint_ia_last = Column(Date, nullable=True)
    maint_ac_last = Column(Date, nullable=True)
    archive_date = Column(Date, nullable=True)

    videofile = Column(Text, nullable=True)

    added_date = Column(Date, nullable=True)

    allow = Column(Boolean, nullable=False, default=True)
    limited = Column(Boolean, nullable=False, default=False)
    deleted = Column(Boolean, nullable=False, default=False)
    ac_exists = Column(Boolean, nullable=False, default=False)
    ac_exists_mkv = Column(Boolean, nullable=False, default=False)

    ia_exists = Column(Boolean, nullable=False, default=False)
    ia_novideo = Column(Boolean, nullable=False, default=False)

    ia_restricted = Column(Boolean, nullable=False, default=False)
    ia_loggedin = Column(Boolean, nullable=False, default=False)
    ia_uploadother = Column(Boolean, nullable=False, default=False)
    ia_dark = Column(Boolean, nullable=False, default=False)
    found = Column(Boolean, nullable=False, default=False)

    sources = relationship('Source', secondary=content_table, back_populates='videos')

    __table_args__ = (
        UniqueConstraint('extractor_data', name='uq_video_extractor_data'),
        Index('ix_video_published', 'published'),
    )


# Trigram indexes for videos.search / search_terms / refresh_many: `ILIKE '%term%'` on title,
# description and tags uses them instead of scanning every video. The tags expression must stay
# CAST(tags AS TEXT), as videos._term_match writes it. Created with the table on a fresh DB, and by
# migration v28 -> v29 on an existing one (production builds them beforehand with CONCURRENTLY).
VIDEO_TRGM_DDL = [
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "CREATE INDEX IF NOT EXISTS ix_video_title_trgm ON video USING gin (title gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_video_description_trgm ON video USING gin (description gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS ix_video_tags_trgm ON video USING gin ((CAST(tags AS TEXT)) gin_trgm_ops)",
]

for _stmt in VIDEO_TRGM_DDL:
    event.listen(Video.__table__, 'after_create', DDL(_stmt))


class Source(Base):
    __tablename__ = 'source'

    id = Column(Integer, primary_key=True)
    extractor_data = Column(String, nullable=False)
    url = Column(String, nullable=False)

    sync_next = Column(DateTime(timezone=True), nullable=True)
    delta = Column(Interval, nullable=False)

    title = Column(String, nullable=True)
    description = Column(Text, nullable=True)
    thumbnail_ytdlp = Column(String, nullable=True)
    thumbnail_ytapi = Column(String, nullable=True)
    tags = Column(JSONB, nullable=True)
    added_date = Column(Date, nullable=True)
    uploader_id = Column(String, nullable=True)
    channel_follower_count = Column(Integer, nullable=True)

    published_at = Column(Date, nullable=True)
    view_count = Column(BigInteger, nullable=True)
    video_count = Column(Integer, nullable=True)

    allow = Column(Boolean, nullable=False, default=True)
    deleted = Column(Boolean, nullable=False, default=False)
    archive_full = Column(Boolean, nullable=False, default=False)
    archive_part = Column(Boolean, nullable=False, default=False)
    archive_latest = Column(Boolean, nullable=False, default=False)
    archive_full_was = Column(Boolean, nullable=False, default=False)
    archive_part_was = Column(Boolean, nullable=False, default=False)

    # kept out of mv_channel (and so off altcen); set by hand, nothing in ytac writes it
    hidden = Column(Boolean, nullable=False, default=False, server_default=text('false'))
    # set by 'ytac-archive mirror': the channel's IA copies are on AC
    ac_mirrored = Column(Boolean, nullable=False, default=False, server_default=text('false'))

    deleted_date = Column(Date, nullable=True)
    deleted_reason = Column(Text, nullable=True)
    # first seen with no public videos while YouTube still has the channel; not deleted
    emptied_date = Column(Date, nullable=True)
    # a deleted channel's last proof it existed (upload or archived page); deleted_date is 'gone by'
    alive_last = Column(Date, nullable=True)
    # when 'wayback sync' is next due; NULL: never done. Year 2999: excluded by hand
    wayback_next = Column(DateTime(timezone=True), nullable=True)
    check_live_last = Column(Date, nullable=True)
    maint_yt_last = Column(Date, nullable=True)
    maint_ia_last = Column(Date, nullable=True)
    maint_ac_last = Column(Date, nullable=True)

    videos = relationship('Video', secondary=content_table, back_populates='sources')

    __table_args__ = (
        UniqueConstraint('extractor_data', name='uq_source_extractor_data'),
        Index('ix_source_sync_next_allow', 'sync_next', 'allow'),
    )

    @property
    def videos_missing(self):
        return len([v for v in self.videos if not v.ia_exists and not v.ac_exists])

    @property
    def videos_saved(self):
        return len([v for v in self.videos if v.ia_exists or v.ac_exists])

    @property
    def videos_total(self):
        return len(self.videos)

    @property
    def videos_deleted(self):
        return len([v for v in self.videos if v.deleted])

    @property
    def videos_live(self):
        return len([v for v in self.videos if v.live_status in ('is_live', 'is_upcoming', 'post_live')])

    @property
    def video_newest(self):
        dates = [v.published for v in self.videos if v.published]
        return max(dates) if dates else None


class Config(Base):
    __tablename__ = 'config'
    id = Column(String, primary_key=True)
    value = Column(String)


class UploadAttempt(Base):
    """One row per upload attempt, skip or YouTube check: the live upload log.

    Same columns and vocabulary as yt-syncac's UploadAttempt (the contract is documented
    there), with TIMESTAMPTZ. Written by ytac sync (destination 'yt') and ytac-archive.
    DDL for existing DBs: migrate.UPLOAD_LOG_DDL. The retired ia_upload_log is an archive
    table with no model.
    """
    __tablename__ = 'upload_attempt'
    id = Column(Integer, primary_key=True, autoincrement=True)
    extractor_id = Column(String, nullable=False)
    destination = Column(String, nullable=False)
    outcome = Column(String, nullable=False)
    error_code = Column(String, nullable=True)
    error_detail = Column(Text, nullable=True)
    skip_reason = Column(String, nullable=True)
    job = Column(String, nullable=False)
    ia_user = Column(String, nullable=True)
    actual_proxy = Column(String, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=False)
    video_duration = Column(Integer, nullable=True)
    video_filesize = Column(BigInteger, nullable=True)
    hostname = Column(String, nullable=True)
    uploaded_bytes = Column(BigInteger, nullable=True)   # sent by a successful AC or IA upload

    __table_args__ = (
        Index('ix_upload_attempt_extractor_id', 'extractor_id', 'finished_at'),
        Index('ix_upload_attempt_outcome', 'outcome', 'error_code'),
        Index('ix_upload_attempt_finished_at', 'finished_at'),
    )


class Category(Base):
    __tablename__ = 'category'
    id = Column(Integer, primary_key=True, autoincrement=False)
    name = Column(String, nullable=False, unique=True)
    icon = Column(String, nullable=False)


class Language(Base):
    __tablename__ = 'language'
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False, unique=True)
    code = Column(String, nullable=False)
    flag = Column(String, nullable=False)
    flag_icon = Column(String, nullable=False)
    tag_filter = Column(Text, nullable=True)


class Translation(Base):
    __tablename__ = 'translation'
    varname = Column(String, primary_key=True)
    en = Column(String, nullable=False)
    de = Column(String, nullable=True)
    es = Column(String, nullable=True)
    fr = Column(String, nullable=True)
    pt = Column(String, nullable=True)
    nl = Column(String, nullable=True)
    it = Column(String, nullable=True)
    se = Column(String, nullable=True)


class Counter(Base):
    __tablename__ = 'counter'
    hash = Column(BigInteger, primary_key=True)


class AltcenUser(Base):
    __tablename__ = 'altcen_user'
    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False)
    email_verified = Column(Boolean, nullable=False, default=False)
    email_subscribed = Column(Boolean, nullable=False, default=True)
    email_action = Column(String, nullable=True)
    password = Column(String, nullable=True)
    watched = Column(ARRAY(String), nullable=True)
    watchlater = Column(ARRAY(String), nullable=True)
    created_date = Column(DateTime(timezone=True), nullable=True)
    email_verified_date = Column(DateTime(timezone=True), nullable=True)
    email_lastsent_date = Column(DateTime(timezone=True), nullable=True)
    updated = Column(DateTime(timezone=True), nullable=True)
    navtabs = Column(ARRAY(String), nullable=True)
    navtabs_index = Column(ARRAY(String), nullable=True)
    username = Column(String, nullable=True)
    description = Column(String, nullable=True)
    public = Column(Boolean, nullable=False, default=False)
    view_counter = Column(Integer, nullable=True)
    contributor = Column(Boolean, nullable=False, default=False)
    settings = Column(JSONB, nullable=True)
    featured_playlist = Column(JSONB, nullable=True)
    # deleting a user deletes their playlists: the ORM deletes the ones it has loaded, the database
    # (ON DELETE CASCADE, as in altcen) the rest. No delete-orphan: a Playlist(user_id=...) needs no user object
    playlists = relationship('Playlist', back_populates='user', cascade='all', passive_deletes=True)


class Playlist(Base):
    __tablename__ = 'playlist'
    id = Column(Integer, primary_key=True)
    hashid = Column(String, nullable=False)
    title = Column(String, nullable=True)
    description = Column(String, nullable=True)
    videos = Column(ARRAY(String), nullable=True)
    video_count = Column(Integer, nullable=True)
    created = Column(DateTime(timezone=True), nullable=True)
    updated = Column(DateTime(timezone=True), nullable=True)
    public = Column(Boolean, nullable=False, default=True)
    view_counter = Column(Integer, nullable=True)
    user_id = Column(Integer, ForeignKey('altcen_user.id', ondelete='CASCADE'), nullable=False)
    featured_video = Column(JSONB, nullable=True)
    featured_video_id = Column(String, nullable=True)
    user = relationship('AltcenUser', back_populates='playlists')


class EmailList(Base):
    __tablename__ = 'email_list'
    id = Column(Integer, primary_key=True)
    email = Column(String, nullable=False)
    username = Column(String, nullable=True)
    source = Column(String, nullable=False)
    subscribed = Column(Boolean, nullable=False, default=True)
    action = Column(String, nullable=True)
    created = Column(DateTime(timezone=True), nullable=True)
    last_sent = Column(DateTime(timezone=True), nullable=True)
    updated = Column(DateTime(timezone=True), nullable=True)


class Findtext(Base):
    __tablename__ = 'find_text'
    term = Column(String, primary_key=True, nullable=False)
    # searched on X too (ytac-archive discover --source tw, billed per call)
    twitter = Column(Boolean, nullable=False, default=False, server_default=text('false'))
    __table_args__ = (Index('ux_find_text_lower', text('lower(term)'), unique=True),)


class FilmotChannel(Base):
    """What Filmot answered about a removed channel (ytac.filmot), so it isn't paid for twice."""
    __tablename__ = 'filmot_channel'
    channel_id = Column(Text, primary_key=True)
    asked_at = Column(DateTime(timezone=True), nullable=False)
    found = Column(Boolean, nullable=False)
    handle = Column(Text, nullable=True)
    username = Column(Text, nullable=True)
    video_count = Column(Integer, nullable=True)                 # as Filmot counts them
    videos_at = Column(DateTime(timezone=True), nullable=True)   # NULL: videos not (all) fetched yet
    data = Column(JSONB, nullable=True)                          # the profile as Filmot sent it


class FilmotVideo(Base):
    """A video as Filmot listed it, paid for once."""
    __tablename__ = 'filmot_video'
    video_id = Column(Text, primary_key=True)
    channel_id = Column(Text, nullable=False, index=True)
    title = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    published = Column(Date, nullable=True)
    duration = Column(Integer, nullable=True)
    view_count = Column(BigInteger, nullable=True)
    fetched_at = Column(DateTime(timezone=True), nullable=False)
    data = Column(JSONB, nullable=True)                          # the record as Filmot sent it


class Crypto(Base):
    __tablename__ = 'crypto'
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    tag = Column(String, nullable=False)
    address = Column(String, nullable=False)


class MaterializedView(MvBase):
    __abstract__ = True


@event.listens_for(Session, 'before_flush')
def _block_mv_writes(session, flush_context, instances):
    """Fail fast with a clear error; PostgreSQL would refuse the write anyway."""
    for obj in (*session.new, *session.dirty, *session.deleted):
        if isinstance(obj, MaterializedView):
            raise RuntimeError(f'Write to read-only materialized view {type(obj).__tablename__!r} blocked')


class MvVideo(MaterializedView):
    __tablename__ = 'mv_video'
    id                    = Column(Integer, primary_key=True)
    archive_date          = Column(Date, nullable=True)
    extractor_data        = Column(String, nullable=False)
    allow                 = Column(Boolean, nullable=False, default=True)
    deleted               = Column(Boolean, nullable=False, default=False)
    limited               = Column(Boolean, nullable=False, default=False)
    published             = Column(Date, nullable=True)
    title                 = Column(String, nullable=True)
    thumbnail_ytdlp       = Column(String, nullable=True)
    thumbnail_ac          = Column(String, nullable=True)
    view_count            = Column(Integer, nullable=True)
    duration              = Column(Integer, nullable=True)
    description           = Column(Text, nullable=True)
    category              = Column(String, nullable=True)
    tags                  = Column(JSONB, nullable=True)
    ia_exists             = Column(Boolean, nullable=True)
    ia_restricted         = Column(Boolean, nullable=True)
    ac_exists             = Column(Boolean, nullable=True)
    view_count_ac         = Column(Integer, nullable=True)
    videofile             = Column(Text, nullable=True)
    ia_dark               = Column(Boolean, nullable=True)
    ia_loggedin           = Column(Boolean, nullable=True)
    ia_novideo            = Column(Boolean, nullable=True)
    deleted_date          = Column(Date, nullable=True)
    source_title          = Column(String, nullable=True)
    source_extractor_data = Column(String, nullable=True)


class MvChannel(MaterializedView):
    __tablename__ = 'mv_channel'
    id                     = Column(Integer, primary_key=True)
    extractor_data         = Column(String, nullable=False)
    url                    = Column(String, nullable=True)
    title                  = Column(String, nullable=True)
    published_at           = Column(Date, nullable=True)
    thumbnail_ytdlp        = Column(String, nullable=True)
    thumbnail_ytapi        = Column(String, nullable=True)
    view_count             = Column(BigInteger, nullable=True)
    channel_follower_count = Column(Integer, nullable=True)
    description            = Column(Text, nullable=True)
    uploader_id            = Column(String, nullable=True)
    deleted                = Column(Boolean, nullable=False, default=False)
    deleted_date           = Column(Date, nullable=True)
    deleted_reason         = Column(Text, nullable=True)
    archive_full           = Column(Boolean, nullable=False, default=False)
    added_date             = Column(Date, nullable=True)
    archive_part           = Column(Boolean, nullable=False, default=False)
    archive_latest         = Column(Boolean, nullable=False, default=False)
    delta                  = Column(Interval, nullable=True)
    archive_full_was       = Column(Boolean, nullable=False, default=False)
    archive_part_was       = Column(Boolean, nullable=False, default=False)
    video_count            = Column(Integer, nullable=True)
    allow                  = Column(Boolean, nullable=False, default=False)
    newest_video           = Column(Date, nullable=True)
    total                  = Column(Integer, nullable=True)
    limited                = Column(Integer, nullable=True)
    archived               = Column(Integer, nullable=True)


class MvCategory(MaterializedView):
    __tablename__ = 'mv_category'
    id          = Column(Integer, primary_key=True)
    name        = Column(String, nullable=False)
    icon        = Column(String, nullable=False)
    video_count = Column(Integer, nullable=False)


class MvPlaylist(MaterializedView):
    __tablename__ = 'mv_playlist'
    id                = Column(Integer, primary_key=True)
    hashid            = Column(String, nullable=False)
    title             = Column(String, nullable=True)
    description       = Column(String, nullable=True)
    user_id           = Column(Integer, nullable=False)
    videos            = Column(ARRAY(String), nullable=True)
    video_count       = Column(Integer, nullable=True)
    view_counter      = Column(Integer, nullable=True)
    created           = Column(DateTime(timezone=True), nullable=True)
    updated           = Column(DateTime(timezone=True), nullable=True)
    public            = Column(Boolean, nullable=False, default=True)
    featured_video    = Column(JSONB, nullable=True)
    featured_video_id = Column(String, nullable=True)

    # cross-registry (MvBase -> Base), so the join is explicit and read-only
    user = relationship(
        AltcenUser,
        primaryjoin=lambda: foreign(MvPlaylist.user_id) == AltcenUser.id,
        viewonly=True,
    )


class MvAltcenUser(MaterializedView):
    __tablename__ = 'mv_altcen_user'
    id                = Column(Integer, primary_key=True)
    username          = Column(String, nullable=True)
    description       = Column(String, nullable=True)
    view_counter      = Column(Integer, nullable=True)
    featured_playlist = Column(JSONB, nullable=True)
    public            = Column(Boolean, nullable=False, default=False)
