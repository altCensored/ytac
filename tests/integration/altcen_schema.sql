-- The altcen tables import_from_altcen.py reads, as pg_dump -s printed them from the production
-- schema (2026-10-30), plus the bare `video` table that `content` points at. Test fixture only:
-- tests/integration/test_import.py creates it in a scratch DB and fills it with sample rows.
-- Not every altcen table is here, only what the importer touches.

CREATE TABLE public.video (
    id integer PRIMARY KEY
);

--
--

--
-- Name: altcen_user; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.altcen_user (
    id integer NOT NULL,
    email text NOT NULL,
    email_verified boolean DEFAULT false NOT NULL,
    password text,
    watched text[],
    watchlater text[],
    created_date timestamp with time zone,
    email_verified_date timestamp with time zone,
    updated timestamp with time zone,
    navtabs text[],
    navtabs_index text[],
    username text NOT NULL,
    description text,
    view_counter integer,
    featured_playlist json,
    settings json,
    public boolean DEFAULT false NOT NULL,
    email_subscribed boolean DEFAULT true NOT NULL,
    email_action text,
    email_lastsent_date timestamp with time zone,
    contributor boolean DEFAULT false NOT NULL
);

--
-- Name: altcen_user_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.altcen_user_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: altcen_user_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.altcen_user_id_seq OWNED BY public.altcen_user.id;

--
-- Name: category; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.category (
    cat_id integer NOT NULL,
    cat_name character varying(255) NOT NULL,
    cat_image character varying(255) NOT NULL
);

--
-- Name: content; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.content (
    source_id integer,
    video_id integer
);

--
-- Name: counter; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.counter (
    hash bigint NOT NULL
);

--
-- Name: counter_hash_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.counter_hash_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: counter_hash_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.counter_hash_seq OWNED BY public.counter.hash;

--
-- Name: crypto; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.crypto (
    id integer NOT NULL,
    name text NOT NULL,
    tag text NOT NULL,
    address text NOT NULL
);

--
-- Name: crypto_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.crypto_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: crypto_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.crypto_id_seq OWNED BY public.crypto.id;

--
-- Name: email_list; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.email_list (
    id integer NOT NULL,
    email text NOT NULL,
    username text NOT NULL,
    firstname text,
    lastname text,
    email_source text NOT NULL,
    email_subscribed boolean DEFAULT true NOT NULL,
    email_action text,
    created_date timestamp with time zone,
    email_lastsent_date timestamp with time zone,
    updated timestamp with time zone
);

--
-- Name: email_list_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.email_list_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: email_list_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.email_list_id_seq OWNED BY public.email_list.id;

--
-- Name: entity; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.entity (
    id integer NOT NULL,
    type character varying NOT NULL,
    prev timestamp without time zone,
    extractor_key text NOT NULL,
    extractor_data character varying NOT NULL,
    allow boolean NOT NULL,
    title character varying,
    views integer,
    likes integer,
    dislikes integer,
    yt_comments integer,
    yt_views integer,
    yt_dislikes integer,
    yt_likes integer,
    published timestamp without time zone,
    description character varying,
    tags character varying,
    category character varying,
    rating double precision,
    thumbnail character varying,
    thumbnail_ac character varying,
    yt_error_message character varying,
    duration integer,
    sync_ia boolean,
    exists_ia boolean,
    yt_deleted boolean,
    sync_iadate timestamp(6) without time zone,
    addeddate timestamp(6) without time zone,
    filesize_approx bigint,
    live_status text,
    restricted_ia boolean,
    loggedin_ia boolean,
    uploaderother_ia boolean,
    exists_ac boolean,
    dark_ia boolean,
    exists_ac_mkv boolean,
    found boolean,
    yt_limited boolean,
    ac_views integer,
    videofile character varying,
    novideo_ia boolean,
    yt_deleted_date timestamp without time zone
);

--
-- Name: entity_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.entity_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: entity_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.entity_id_seq OWNED BY public.entity.id;

--
-- Name: find_text; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.find_text (
    term character varying NOT NULL
);

--
-- Name: ia_upload_log; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ia_upload_log (
    date timestamp without time zone NOT NULL,
    extractor_id character varying NOT NULL,
    log_code character varying,
    hostname character varying,
    ip_add character varying,
    job character varying,
    "user" character varying,
    proxy character varying,
    log_full character varying,
    video_duration integer,
    ia_status_code character varying(32),
    video_filesize bigint,
    id integer NOT NULL
);

--
-- Name: ia_upload_log_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ia_upload_log_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: ia_upload_log_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ia_upload_log_id_seq OWNED BY public.ia_upload_log.id;

--
-- Name: ia_user_new; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.ia_user_new (
    id integer NOT NULL,
    "user" character varying NOT NULL,
    s3_access character varying,
    s3_secret character varying,
    name character varying,
    success integer,
    failure integer,
    disable boolean
);

--
-- Name: ia_user_new_1_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.ia_user_new_1_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: ia_user_new_1_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.ia_user_new_1_id_seq OWNED BY public.ia_user_new.id;

--
-- Name: language; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.language (
    lang_id integer NOT NULL,
    lang_name character varying NOT NULL,
    lang_image character varying NOT NULL,
    lang_tagstring character varying NOT NULL,
    lang_code character varying NOT NULL,
    lang_image_css character varying(255)
);

--
-- Name: playlist; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.playlist (
    id integer NOT NULL,
    hashid character varying NOT NULL,
    title text,
    user_id integer NOT NULL,
    description text,
    videos text[],
    video_count integer,
    view_counter integer,
    created timestamp with time zone,
    updated timestamp with time zone,
    public boolean DEFAULT true NOT NULL,
    featured_video json,
    featured_video_id character varying
);

--
-- Name: playlist_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.playlist_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: playlist_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.playlist_id_seq OWNED BY public.playlist.id;

--
-- Name: source; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.source (
    id integer NOT NULL,
    next timestamp without time zone NOT NULL,
    delta interval NOT NULL,
    url character varying NOT NULL,
    extractor_match character varying NOT NULL,
    source_name character varying,
    ytc_etag character varying,
    ytc_id character varying,
    ytc_title character varying,
    ytc_description character varying,
    ytc_customurl character varying,
    ytc_publishedat date,
    ytc_thumbnailurl character varying,
    ytc_viewcount bigint,
    ytc_subscribercount integer,
    ytc_videocount integer,
    ytc_deleted boolean,
    ytc_deleteddate date,
    ytc_archive boolean,
    ytc_addeddate timestamp(6) without time zone,
    ytc_partarchive boolean,
    next_resync timestamp without time zone,
    ytc_latestarchive boolean,
    s3_ia boolean,
    s3_ac boolean,
    s3_mirror boolean,
    was_full boolean,
    was_part boolean,
    ytc_thumbnail character varying,
    ytc_moddate date
);

--
-- Name: translation; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.translation (
    varname text NOT NULL,
    en text NOT NULL,
    de text,
    es text,
    fr text,
    pt text,
    nl text,
    it text,
    se text
);

--
-- Name: upload_attempt; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.upload_attempt (
    id integer NOT NULL,
    extractor_id character varying NOT NULL,
    destination character varying NOT NULL,
    outcome character varying NOT NULL,
    error_code character varying,
    error_detail text,
    skip_reason character varying,
    job character varying NOT NULL,
    ia_user character varying,
    actual_proxy character varying,
    started_at timestamp without time zone NOT NULL,
    finished_at timestamp without time zone NOT NULL,
    video_duration integer,
    video_filesize bigint,
    hostname character varying
);

--
-- Name: upload_attempt_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.upload_attempt_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

--
-- Name: upload_attempt_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.upload_attempt_id_seq OWNED BY public.upload_attempt.id;

--
-- Name: altcen_user id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.altcen_user ALTER COLUMN id SET DEFAULT nextval('public.altcen_user_id_seq'::regclass);

--
-- Name: counter hash; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.counter ALTER COLUMN hash SET DEFAULT nextval('public.counter_hash_seq'::regclass);

--
-- Name: crypto id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.crypto ALTER COLUMN id SET DEFAULT nextval('public.crypto_id_seq'::regclass);

--
-- Name: email_list id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_list ALTER COLUMN id SET DEFAULT nextval('public.email_list_id_seq'::regclass);

--
-- Name: entity id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entity ALTER COLUMN id SET DEFAULT nextval('public.entity_id_seq'::regclass);

--
-- Name: ia_upload_log id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ia_upload_log ALTER COLUMN id SET DEFAULT nextval('public.ia_upload_log_id_seq'::regclass);

--
-- Name: ia_user_new id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ia_user_new ALTER COLUMN id SET DEFAULT nextval('public.ia_user_new_1_id_seq'::regclass);

--
-- Name: playlist id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.playlist ALTER COLUMN id SET DEFAULT nextval('public.playlist_id_seq'::regclass);

--
-- Name: upload_attempt id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.upload_attempt ALTER COLUMN id SET DEFAULT nextval('public.upload_attempt_id_seq'::regclass);

--
-- Name: entity entity_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entity
    ADD CONSTRAINT entity_pkey PRIMARY KEY (id);

--
-- Name: source source_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.source
    ADD CONSTRAINT source_pkey PRIMARY KEY (id);

--
-- Name: entity _entity_extractor_type; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.entity
    ADD CONSTRAINT _entity_extractor_type UNIQUE (extractor_key, extractor_data, type);

--
-- Name: altcen_user altcen_user_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.altcen_user
    ADD CONSTRAINT altcen_user_pkey PRIMARY KEY (id);

--
-- Name: language cat_id; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.language
    ADD CONSTRAINT cat_id UNIQUE (lang_id);

--
-- Name: language cat_id_name; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.language
    ADD CONSTRAINT cat_id_name UNIQUE (lang_id, lang_name);

--
-- Name: category category_copy2_cat_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.category
    ADD CONSTRAINT category_copy2_cat_id_key UNIQUE (cat_id);

--
-- Name: category category_copy2_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.category
    ADD CONSTRAINT category_copy2_pkey PRIMARY KEY (cat_id, cat_name);

--
-- Name: language category_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.language
    ADD CONSTRAINT category_pkey PRIMARY KEY (lang_id, lang_name, lang_code);

--
-- Name: content content_video_source_unique; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content
    ADD CONSTRAINT content_video_source_unique UNIQUE (video_id, source_id);

--
-- Name: counter counter_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.counter
    ADD CONSTRAINT counter_pkey PRIMARY KEY (hash);

--
-- Name: crypto crypto_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.crypto
    ADD CONSTRAINT crypto_pkey PRIMARY KEY (id);

--
-- Name: email_list email_list_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.email_list
    ADD CONSTRAINT email_list_pkey PRIMARY KEY (id);

--
-- Name: find_text find_text_pk; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.find_text
    ADD CONSTRAINT find_text_pk PRIMARY KEY (term);

--
-- Name: ia_upload_log ia_upload_log_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ia_upload_log
    ADD CONSTRAINT ia_upload_log_pkey PRIMARY KEY (id);

--
-- Name: ia_user_new ia_user_new_1_pk; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ia_user_new
    ADD CONSTRAINT ia_user_new_1_pk PRIMARY KEY (id);

--
-- Name: ia_user_new ia_user_new_1_unique; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.ia_user_new
    ADD CONSTRAINT ia_user_new_1_unique UNIQUE ("user");

--
-- Name: playlist playlist_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.playlist
    ADD CONSTRAINT playlist_pkey PRIMARY KEY (id);

--
-- Name: upload_attempt upload_attempt_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.upload_attempt
    ADD CONSTRAINT upload_attempt_pkey PRIMARY KEY (id);

--
-- Name: translation varname_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.translation
    ADD CONSTRAINT varname_key PRIMARY KEY (varname);

--
-- Name: idx_content_source_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_content_source_id ON public.content USING btree (source_id);

--
-- Name: idx_content_video_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX idx_content_video_id ON public.content USING btree (video_id);

--
-- Name: ix_ia_upload_log_code_date; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ia_upload_log_code_date ON public.ia_upload_log USING btree (log_code, date);

--
-- Name: ix_ia_upload_log_extractor_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_ia_upload_log_extractor_id ON public.ia_upload_log USING btree (extractor_id);

--
-- Name: playlist_id_idx; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX playlist_id_idx ON public.playlist USING btree (id);

--
-- Name: content content_source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content
    ADD CONSTRAINT content_source_id_fkey FOREIGN KEY (source_id) REFERENCES public.source(id) ON UPDATE CASCADE ON DELETE CASCADE;

--
-- Name: content content_video_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.content
    ADD CONSTRAINT content_video_id_fkey FOREIGN KEY (video_id) REFERENCES public.video(id) ON UPDATE CASCADE ON DELETE CASCADE;

--
-- Name: playlist playlist_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.playlist
    ADD CONSTRAINT playlist_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.altcen_user(id) ON DELETE CASCADE;

--
-- Name: source source_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.source
    ADD CONSTRAINT source_id_fkey FOREIGN KEY (id) REFERENCES public.entity(id) ON UPDATE CASCADE ON DELETE CASCADE;

--
--
