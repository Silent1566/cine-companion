CREATE TABLE avatar_assets (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('vrm', 'live2d', 'builtin_procedural')),
    entry_path TEXT,
    thumbnail_path TEXT,
    expression_map_json TEXT NOT NULL DEFAULT '{}',
    is_builtin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE personas (
    id TEXT PRIMARY KEY NOT NULL,
    name TEXT NOT NULL,
    tagline TEXT NOT NULL DEFAULT '',
    system_persona TEXT NOT NULL DEFAULT '',
    speaking_style TEXT NOT NULL DEFAULT '',
    watch_chattiness TEXT NOT NULL DEFAULT 'balanced'
        CHECK (watch_chattiness IN ('quiet', 'balanced', 'chatty')),
    user_nickname TEXT NOT NULL DEFAULT '',
    avatar_asset_id TEXT NOT NULL DEFAULT 'builtin-default-3d' REFERENCES avatar_assets(id),
    tts_voice TEXT NOT NULL DEFAULT 'zh-CN-XiaoxiaoNeural',
    bond_stage TEXT NOT NULL DEFAULT 'acquaintance',
    total_watch_minutes INTEGER NOT NULL DEFAULT 0,
    completed_titles_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE watch_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    client_type TEXT NOT NULL
        CHECK (client_type IN ('web_local', 'web_capture', 'webhtv_pc', 'webhtv_android')),
    media_ref_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'completed', 'abandoned')),
    max_position_ms INTEGER NOT NULL DEFAULT 0,
    duration_watched_ms INTEGER NOT NULL DEFAULT 0,
    proactive_mode TEXT NOT NULL DEFAULT 'balanced'
        CHECK (proactive_mode IN ('quiet', 'balanced', 'chatty')),
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at TEXT
);

CREATE TABLE messages (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    watch_session_id TEXT REFERENCES watch_sessions(id) ON DELETE SET NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'danmaku')),
    content TEXT NOT NULL,
    emotion TEXT,
    playback_ms INTEGER,
    consolidated INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX messages_session ON messages(persona_id, session_id, created_at);

CREATE TABLE memories (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN (
        'episodic', 'preference', 'disliked', 'fact', 'inside_joke', 'prediction'
    )),
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    search_tokens TEXT NOT NULL DEFAULT '',
    media_ref_key TEXT,
    importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    embedding_json TEXT,
    source_session_id TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_recalled_at TEXT,
    recall_count INTEGER NOT NULL DEFAULT 0,
    superseded_by TEXT REFERENCES memories(id) ON DELETE SET NULL
);

CREATE INDEX memories_persona ON memories(persona_id, superseded_by);

CREATE VIRTUAL TABLE memories_fts USING fts5(
    memory_id UNINDEXED,
    persona_id UNINDEXED,
    summary,
    detail,
    search_tokens,
    tokenize='unicode61'
);

CREATE TABLE watch_diaries (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    watch_session_id TEXT REFERENCES watch_sessions(id) ON DELETE SET NULL,
    media_ref_json TEXT NOT NULL,
    title TEXT NOT NULL,
    episode_label TEXT,
    watched_date TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    highlights_json TEXT NOT NULL DEFAULT '[]',
    user_rating REAL,
    companion_rating REAL,
    companion_review TEXT,
    snapshot_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE media_items (
    media_key TEXT PRIMARY KEY NOT NULL,
    tmdb_id INTEGER,
    imdb_id TEXT,
    douban_id TEXT,
    media_type TEXT NOT NULL,
    title TEXT NOT NULL,
    original_title TEXT,
    year INTEGER,
    poster_url TEXT,
    genres_json TEXT NOT NULL DEFAULT '[]',
    external_ratings_json TEXT NOT NULL DEFAULT '{}',
    watch_status TEXT NOT NULL DEFAULT 'none'
        CHECK (watch_status IN ('none', 'watchlist', 'watching', 'watched', 'dropped')),
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE user_ratings (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    media_key TEXT NOT NULL REFERENCES media_items(media_key) ON DELETE CASCADE,
    season INTEGER,
    episode INTEGER,
    user_score REAL CHECK (user_score BETWEEN 0 AND 10),
    user_note TEXT,
    companion_score REAL CHECK (companion_score BETWEEN 0 AND 10),
    companion_note TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE taste_traits (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    category TEXT NOT NULL CHECK (category IN (
        'genre_like', 'genre_dislike', 'creator_like', 'trope_dislike', 'pacing_pref', 'mood_pref'
    )),
    label TEXT NOT NULL,
    confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    evidence_count INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(persona_id, category, label)
);

CREATE TABLE bond_milestones (
    id TEXT PRIMARY KEY NOT NULL,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    related_diary_id TEXT REFERENCES watch_diaries(id) ON DELETE SET NULL,
    achieved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(persona_id, code)
);

CREATE TABLE provider_configs (
    slot TEXT PRIMARY KEY NOT NULL CHECK (slot IN (
        'chat', 'vision', 'memory', 'embedding', 'tts', 'stt', 'tmdb', 'douban'
    )),
    provider TEXT NOT NULL,
    base_url TEXT,
    model TEXT,
    api_key_ref TEXT,
    options_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO avatar_assets (id, name, format, is_builtin)
VALUES ('builtin-default-3d', '内置 3D 形象', 'builtin_procedural', 1);

INSERT OR IGNORE INTO personas (
    id, name, system_persona, avatar_asset_id, bond_stage, watch_chattiness
) VALUES (
    'persona-default', '小影', '你是小影，陪用户一起看电影、聊电影，不剧透。',
    'builtin-default-3d', 'acquaintance', 'balanced'
);
