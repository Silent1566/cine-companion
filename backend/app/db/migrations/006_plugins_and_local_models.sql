-- Local AI model installs and DSH-style plugin ecosystem registry

CREATE TABLE IF NOT EXISTS installed_plugins (
  id            TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  version       TEXT NOT NULL,
  source_type   TEXT NOT NULL CHECK (source_type IN ('builtin', 'catalog', 'local_dir', 'zip_upload')),
  source_ref    TEXT NOT NULL DEFAULT '',
  install_dir   TEXT NOT NULL,
  enabled       INTEGER NOT NULL DEFAULT 1,
  settings_json TEXT NOT NULL DEFAULT '{}',
  manifest_json TEXT NOT NULL,
  installed_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS local_model_installs (
  model_id    TEXT PRIMARY KEY,
  kind        TEXT NOT NULL CHECK (kind IN ('llm', 'tts', 'stt')),
  engine      TEXT NOT NULL,
  status      TEXT NOT NULL CHECK (status IN ('not_installed', 'downloading', 'installed', 'error')),
  local_path  TEXT NOT NULL DEFAULT '',
  size_bytes  INTEGER NOT NULL DEFAULT 0,
  error       TEXT NOT NULL DEFAULT '',
  updated_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
