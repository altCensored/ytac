-- ytac schema v23: the DDL create_all sends to PostgreSQL for ytac/db.py at git commit 5db8c74
-- (SCHEMA_VERSION = 23), captured with sqlalchemy.create_mock_engine; no data.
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
	added_date DATE, 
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

CREATE INDEX ix_video_extractor ON video (extractor_key, extractor_data);

CREATE INDEX ix_video_published ON video (published);

CREATE INDEX ix_video_available ON video (available);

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
	deleted_date DATE, 
	maint_yt_last DATE, 
	maint_ia_last DATE, 
	maint_ac_last DATE, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_source_extractor UNIQUE (extractor_key, extractor_data)
);

CREATE INDEX ix_source_extractor_match ON source (extractor_key, extractor_match);

CREATE INDEX ix_source_extractor ON source (extractor_key, extractor_data);

CREATE INDEX ix_source_sync_next_allow ON source (sync_next, allow);

CREATE TABLE config (
	id VARCHAR NOT NULL, 
	value VARCHAR, 
	PRIMARY KEY (id)
);

CREATE TABLE category (
	id INTEGER NOT NULL, 
	name VARCHAR NOT NULL, 
	icon VARCHAR NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE TABLE language (
	id SERIAL NOT NULL, 
	name VARCHAR NOT NULL, 
	code VARCHAR NOT NULL, 
	flag VARCHAR NOT NULL, 
	flag_icon VARCHAR NOT NULL, 
	tag_filter TEXT, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE TABLE translation (
	varname VARCHAR NOT NULL, 
	en VARCHAR NOT NULL, 
	de VARCHAR, 
	es VARCHAR, 
	fr VARCHAR, 
	pt VARCHAR, 
	nl VARCHAR, 
	it VARCHAR, 
	se VARCHAR, 
	PRIMARY KEY (varname)
);

CREATE TABLE counter (
	hash BIGSERIAL NOT NULL, 
	PRIMARY KEY (hash)
);

CREATE TABLE altcen_user (
	id SERIAL NOT NULL, 
	email VARCHAR NOT NULL, 
	email_verified BOOLEAN NOT NULL, 
	email_subscribed BOOLEAN NOT NULL, 
	email_action VARCHAR, 
	password VARCHAR, 
	watched VARCHAR[], 
	watchlater VARCHAR[], 
	created_date TIMESTAMP WITH TIME ZONE, 
	email_verified_date TIMESTAMP WITH TIME ZONE, 
	email_lastsent_date TIMESTAMP WITH TIME ZONE, 
	updated TIMESTAMP WITH TIME ZONE, 
	navtabs VARCHAR[], 
	navtabs_index VARCHAR[], 
	username VARCHAR, 
	description VARCHAR, 
	public BOOLEAN NOT NULL, 
	view_counter INTEGER, 
	contributor BOOLEAN NOT NULL, 
	settings JSONB, 
	featured_playlist JSONB, 
	PRIMARY KEY (id)
);

CREATE TABLE email_list (
	id SERIAL NOT NULL, 
	email VARCHAR NOT NULL, 
	username VARCHAR, 
	source VARCHAR NOT NULL, 
	subscribed BOOLEAN NOT NULL, 
	action VARCHAR, 
	created TIMESTAMP WITH TIME ZONE, 
	last_sent TIMESTAMP WITH TIME ZONE, 
	updated TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);

CREATE TABLE find_text (
	term VARCHAR NOT NULL, 
	PRIMARY KEY (term)
);

CREATE TABLE ia_user (
	id SERIAL NOT NULL, 
	"user" VARCHAR NOT NULL, 
	name VARCHAR, 
	s3_access VARCHAR, 
	s3_secret VARCHAR, 
	success INTEGER NOT NULL, 
	failure INTEGER NOT NULL, 
	disable BOOLEAN NOT NULL, 
	last_slowdown_at TIMESTAMP WITH TIME ZONE, 
	cooldown_until TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	UNIQUE ("user")
);

CREATE TABLE crypto (
	id SERIAL NOT NULL, 
	name VARCHAR NOT NULL, 
	tag VARCHAR NOT NULL, 
	address VARCHAR NOT NULL, 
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

CREATE TABLE playlist (
	id SERIAL NOT NULL, 
	hashid VARCHAR NOT NULL, 
	title VARCHAR, 
	description VARCHAR, 
	videos VARCHAR[], 
	video_count INTEGER, 
	created TIMESTAMP WITH TIME ZONE, 
	updated TIMESTAMP WITH TIME ZONE, 
	public BOOLEAN NOT NULL, 
	view_counter INTEGER, 
	user_id INTEGER NOT NULL, 
	featured_video JSONB, 
	featured_video_id VARCHAR, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES altcen_user (id)
);

CREATE TABLE ia_upload_log (
	id SERIAL NOT NULL, 
	video_id INTEGER NOT NULL, 
	extractor_id VARCHAR NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	ended_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	dest VARCHAR NOT NULL, 
	log_code VARCHAR, 
	hostname VARCHAR, 
	job VARCHAR, 
	"user" VARCHAR, 
	proxy VARCHAR, 
	log_full TEXT, 
	error_detail JSONB, 
	ia_status_code VARCHAR(32), 
	ia_task_id VARCHAR, 
	ia_item_existed BOOLEAN, 
	video_filesize BIGINT, 
	yt_filesize_actual BIGINT, 
	yt_format VARCHAR, 
	PRIMARY KEY (id), 
	FOREIGN KEY(video_id) REFERENCES video (id) ON DELETE CASCADE
);

CREATE INDEX ix_ia_upload_log_user_ended ON ia_upload_log ("user", ended_at);

CREATE INDEX ix_ia_upload_log_code_ended ON ia_upload_log (log_code, ended_at);

CREATE INDEX ix_ia_upload_log_video_id ON ia_upload_log (video_id);

