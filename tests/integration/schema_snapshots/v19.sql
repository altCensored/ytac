-- ytac schema v19: the DDL create_all sends to PostgreSQL for ytac/db.py at git commit da13b67
-- (SCHEMA_VERSION = 19), captured with sqlalchemy.create_mock_engine; no data.
-- A frozen fixture for tests/integration/test_migrate.py. Don't edit it.

CREATE TABLE video (
	id SERIAL NOT NULL, 
	extractor_key VARCHAR NOT NULL, 
	extractor_data VARCHAR NOT NULL, 
	title VARCHAR, 
	description TEXT, 
	thumbnail_ytdlp VARCHAR, 
	thumbnail_ac VARCHAR, 
	tags JSONB, 
	category VARCHAR, 
	view_count INTEGER, 
	published DATE, 
	duration INTEGER, 
	view_count_ac INTEGER, 
	filesize_approx BIGINT, 
	unavailable_date DATE, 
	unavailable_reason TEXT, 
	live_status VARCHAR, 
	check_live_last TIMESTAMP WITH TIME ZONE, 
	live_since TIMESTAMP WITH TIME ZONE, 
	maint_yt_last DATE, 
	maint_ia_last DATE, 
	maint_ac_last DATE, 
	archive_date DATE, 
	videofile TEXT, 
	allow BOOLEAN NOT NULL, 
	available BOOLEAN NOT NULL, 
	limited BOOLEAN NOT NULL, 
	deleted BOOLEAN NOT NULL, 
	ac_exists BOOLEAN NOT NULL, 
	ac_exists_mkv BOOLEAN NOT NULL, 
	ia_exists BOOLEAN NOT NULL, 
	ia_novideo BOOLEAN NOT NULL, 
	ia_restricted BOOLEAN NOT NULL, 
	ia_loggedin BOOLEAN NOT NULL, 
	ia_uploadother BOOLEAN NOT NULL, 
	ia_dark BOOLEAN NOT NULL, 
	found BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_video_extractor UNIQUE (extractor_key, extractor_data)
);

CREATE INDEX ix_video_available ON video (available);

CREATE INDEX ix_video_published ON video (published);

CREATE INDEX ix_video_extractor ON video (extractor_key, extractor_data);

CREATE INDEX ix_video_tags_gin ON video USING gin (tags);

CREATE TABLE source (
	id SERIAL NOT NULL, 
	extractor_key VARCHAR NOT NULL, 
	extractor_data VARCHAR NOT NULL, 
	extractor_match VARCHAR NOT NULL, 
	url VARCHAR NOT NULL, 
	sync_last TIMESTAMP WITH TIME ZONE, 
	sync_next TIMESTAMP WITH TIME ZONE, 
	delta INTERVAL NOT NULL, 
	title VARCHAR, 
	description TEXT, 
	thumbnail_ytdlp VARCHAR, 
	thumbnail_ytapi VARCHAR, 
	tags JSONB, 
	added_date DATE, 
	uploader_id VARCHAR, 
	channel_follower_count INTEGER, 
	published_at DATE, 
	view_count BIGINT, 
	video_count INTEGER, 
	allow BOOLEAN NOT NULL, 
	deleted BOOLEAN NOT NULL, 
	archive_full BOOLEAN NOT NULL, 
	archive_part BOOLEAN NOT NULL, 
	archive_latest BOOLEAN NOT NULL, 
	archive_full_was BOOLEAN NOT NULL, 
	archive_part_was BOOLEAN NOT NULL, 
	available BOOLEAN NOT NULL, 
	unavailable_date DATE, 
	maint_yt_last DATE, 
	maint_ia_last DATE, 
	maint_ac_last DATE, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_source_extractor UNIQUE (extractor_key, extractor_data)
);

CREATE INDEX ix_source_sync_next_allow ON source (sync_next, allow);

CREATE INDEX ix_source_extractor ON source (extractor_key, extractor_data);

CREATE INDEX ix_source_extractor_match ON source (extractor_key, extractor_match);

CREATE TABLE config (
	id VARCHAR NOT NULL, 
	value VARCHAR, 
	PRIMARY KEY (id)
);

CREATE TABLE content (
	source_id INTEGER NOT NULL, 
	video_id INTEGER NOT NULL, 
	PRIMARY KEY (source_id, video_id), 
	FOREIGN KEY(source_id) REFERENCES source (id) ON DELETE CASCADE, 
	FOREIGN KEY(video_id) REFERENCES video (id) ON DELETE CASCADE
);

CREATE INDEX ix_content_video_source ON content (video_id, source_id);

