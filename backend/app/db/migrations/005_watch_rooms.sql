-- M2/M3 watch room participants and subtitle index for spoiler-guarded co-watching.
CREATE TABLE IF NOT EXISTS watch_session_participants (
    watch_session_id TEXT NOT NULL REFERENCES watch_sessions(id) ON DELETE CASCADE,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    role_order INTEGER NOT NULL DEFAULT 0,
    joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (watch_session_id, persona_id)
);

CREATE INDEX IF NOT EXISTS watch_participants_persona
    ON watch_session_participants(persona_id, watch_session_id);

CREATE TABLE IF NOT EXISTS watch_subtitles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_session_id TEXT NOT NULL REFERENCES watch_sessions(id) ON DELETE CASCADE,
    cue_index INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    text TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS watch_subtitles_session_end
    ON watch_subtitles(watch_session_id, end_ms, start_ms);
