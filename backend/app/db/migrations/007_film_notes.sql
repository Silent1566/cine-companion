-- Only attributed fragments; no player/session payloads or transcripts.
CREATE TABLE film_notes (
    id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('pack', 'edited', 'clue', 'extract')),
    topic TEXT NOT NULL CHECK (length(topic) BETWEEN 1 AND 64),
    text TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 320),
    source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 96),
    pack_digest BLOB,
    media_type TEXT CHECK (media_type IN ('movie', 'tv')),
    title TEXT,
    title_key BLOB,
    year INTEGER,
    tmdb_id INTEGER,
    season INTEGER,
    episode INTEGER,
    position_ms INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        (media_type IS NULL AND title IS NULL AND title_key IS NULL AND year IS NULL
         AND tmdb_id IS NULL AND season IS NULL AND episode IS NULL AND position_ms IS NULL
         AND kind IN ('pack', 'edited'))
        OR (media_type IS NOT NULL AND title IS NOT NULL AND title_key IS NOT NULL
            AND (year IS NOT NULL OR tmdb_id IS NOT NULL)
            AND season IS NOT NULL AND episode IS NOT NULL AND position_ms IS NOT NULL)
    )
);
CREATE INDEX film_notes_by_pack ON film_notes(pack_digest) WHERE pack_digest IS NOT NULL;
CREATE INDEX film_notes_by_tmdb ON film_notes(media_type, tmdb_id, season, episode, position_ms);
CREATE INDEX film_notes_by_title ON film_notes(media_type, title_key, year, season, episode, position_ms);

-- Retain only deduplication coordinates after a correction or deletion.
CREATE TABLE film_auto_points (
    media_type TEXT NOT NULL,
    title_key BLOB NOT NULL,
    year INTEGER,
    tmdb_id INTEGER,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    position_ms INTEGER NOT NULL
);
CREATE INDEX film_points_by_tmdb ON film_auto_points(media_type, tmdb_id, season, episode);
CREATE INDEX film_points_by_title ON film_auto_points(media_type, title_key, year, season, episode);

CREATE TABLE film_model (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    tag TEXT NOT NULL DEFAULT ''
);
INSERT INTO film_model(id) VALUES (1);
