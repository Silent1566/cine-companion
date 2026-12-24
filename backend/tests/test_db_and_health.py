import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth import verify_ws_token
from app.config import Settings
from app.db.database import MIGRATIONS, Database
from app.main import create_app
from app.schemas.common import AvatarCommand, MediaRef, SourceRef, WsEnvelope


def test_database_initializes_all_tables_and_fts(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual table')"
        ).fetchall()
    names = {row[0] for row in rows}
    expected = {
        "personas", "messages", "memories", "memories_fts",
        "watch_sessions", "watch_diaries", "media_items",
        "user_ratings", "taste_traits", "bond_milestones",
        "avatar_assets", "provider_configs",
    }
    assert expected.issubset(names)
    with closing(db.connect()) as conn:
        columns = {
            table: {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for table in ("messages", "memories", "media_items")
        }
    assert "consolidated" in columns["messages"]
    assert "search_tokens" in columns["memories"]
    assert {"original_title", "source_ref_json"}.issubset(columns["media_items"])


def test_database_initialize_rejects_empty_migrations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.db.database as database_module

    empty = tmp_path / "empty-migrations"
    empty.mkdir()
    monkeypatch.setattr(database_module, "MIGRATIONS", empty)
    with pytest.raises(RuntimeError, match="No SQL migration scripts found"):
        Database(tmp_path / "empty.db").initialize()


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "cine.db")
    database.initialize()
    return database


def test_every_connection_uses_wal_and_foreign_keys(db: Database) -> None:
    for _ in range(2):
        with closing(db.connect()) as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_reinitialization_preserves_the_seeded_persona(db: Database) -> None:
    with closing(db.connect()) as conn, conn:
        seed = conn.execute(
            "SELECT a.id, a.format, a.is_builtin, p.bond_stage, p.watch_chattiness "
            "FROM personas p JOIN avatar_assets a ON a.id = p.avatar_asset_id "
            "WHERE p.id = 'persona-default'"
        ).fetchone()
        assert tuple(seed) == (
            "builtin-default-3d", "builtin_procedural", 1, "acquaintance", "balanced"
        )
        conn.execute("UPDATE personas SET name = 'Edited' WHERE id = 'persona-default'")

    expected_migrations = len(list(MIGRATIONS.glob("*.sql")))
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == expected_migrations
    db.initialize()
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == expected_migrations
        assert conn.execute("SELECT name FROM personas").fetchone()["name"] == "Edited"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_builtin_companions_upgrade_preserves_custom_data_and_isolates_memories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.db.database as database_module

    legacy_migrations = tmp_path / "legacy-migrations"
    legacy_migrations.mkdir()
    for name in ("001_initial.sql", "002_media_source_ref.sql"):
        (legacy_migrations / name).write_text(
            (MIGRATIONS / name).read_text(encoding="utf-8"), encoding="utf-8"
        )
    monkeypatch.setattr(database_module, "MIGRATIONS", legacy_migrations)
    database = Database(tmp_path / "upgrade.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO avatar_assets(id, name, format, is_builtin) VALUES (?, ?, ?, ?)",
            ("custom-look", "我的形象", "builtin_procedural", 0),
        )
        conn.execute(
            "UPDATE personas SET name=?, tagline=?, user_nickname=?, avatar_asset_id=?, tts_voice=? "
            "WHERE id='persona-default'",
            ("自定义小影", "自定义签名", "昵称", "custom-look", "zh-CN-XiaoxiaoNeural"),
        )
        conn.execute(
            "INSERT INTO provider_configs(slot, provider, model) VALUES ('chat', 'openai_compatible', 'local-model')"
        )
        conn.execute(
            "INSERT INTO memories(id, persona_id, kind, summary) VALUES (?, ?, 'fact', ?)",
            ("legacy-memory", "persona-default", "保留的小影记忆"),
        )
    monkeypatch.setattr(database_module, "MIGRATIONS", MIGRATIONS)
    database.initialize()

    with closing(database.connect()) as conn, conn:
        companions = conn.execute(
            "SELECT p.id, p.name, p.avatar_asset_id, p.tts_voice, a.format "
            "FROM personas p JOIN avatar_assets a ON a.id=p.avatar_asset_id "
            "ORDER BY p.created_at, p.id"
        ).fetchall()
        assert [(row["id"], row["name"], row["avatar_asset_id"], row["format"])
                for row in companions] == [
            ("persona-default", "自定义小影", "custom-look", "builtin_procedural"),
            ("persona-male", "阿澈", "builtin-male", "builtin_procedural"),
            ("persona-pet", "栗子", "builtin-pet", "builtin_procedural"),
        ]
        assert conn.execute("SELECT name FROM avatar_assets WHERE id='builtin-default-3d'").fetchone()[0] == "小影·程序化形象"
        assert conn.execute("SELECT model FROM provider_configs WHERE slot='chat'").fetchone()[0] == "local-model"
        assert conn.execute(
            "SELECT summary FROM memories WHERE id='legacy-memory' AND persona_id='persona-default'"
        ).fetchone()[0] == "保留的小影记忆"
        conn.execute(
            "INSERT INTO memories(id, persona_id, kind, summary) VALUES (?, ?, 'fact', ?)",
            ("m-default", "persona-default", "小影的独立记忆"),
        )
        conn.execute(
            "INSERT INTO memories(id, persona_id, kind, summary) VALUES (?, ?, 'fact', ?)",
            ("m-male", "persona-male", "阿澈的独立记忆"),
        )
        assert conn.execute("SELECT persona_id FROM memories WHERE id='m-default'").fetchone()[0] == "persona-default"
        assert conn.execute("SELECT persona_id FROM memories WHERE id='m-male'").fetchone()[0] == "persona-male"

    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.execute("DELETE FROM personas WHERE id='persona-male'")
    database.initialize()
    with closing(database.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM personas").fetchone()[0] == 2


def test_new_database_seeds_three_ordered_independent_companions(db: Database) -> None:
    with closing(db.connect()) as conn:
        rows = conn.execute(
            "SELECT id, name, avatar_asset_id, tts_voice, speaking_style "
            "FROM personas ORDER BY created_at, id"
        ).fetchall()
        assert [(row["id"], row["name"], row["avatar_asset_id"]) for row in rows] == [
            ("persona-default", "小影", "builtin-default-3d"),
            ("persona-male", "阿澈", "builtin-male"),
            ("persona-pet", "栗子", "builtin-pet"),
        ]
        assert len({row["tts_voice"] for row in rows}) == 3
        assert len({row["speaking_style"] for row in rows}) == 3
        assert conn.execute("SELECT count(*) FROM avatar_assets WHERE is_builtin=1").fetchone()[0] == 3


def test_memory_fts_matches_text_and_bigrams_but_not_ids(db: Database) -> None:
    with closing(db.connect()) as conn:
        conn.execute(
            "INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens) "
            "VALUES ('identifier', 'owner', 'mystery', 'clue', '管家 真凶')"
        )
        query = "SELECT memory_id FROM memories_fts WHERE memories_fts MATCH ?"
        for term in ("mystery", "clue", "管家"):
            assert conn.execute(query, (term,)).fetchone()[0] == "identifier"
        for term in ("identifier", "owner"):
            assert conn.execute(query, (term,)).fetchone() is None


def test_persona_traits_and_milestones_are_unique(db: Database) -> None:
    with closing(db.connect()) as conn:
        for statement in (
            "INSERT INTO taste_traits(id, persona_id, category, label, confidence) "
            "VALUES (?, 'persona-default', 'genre_like', 'mystery', 0.9)",
            "INSERT INTO bond_milestones(id, persona_id, code, title, description) "
            "VALUES (?, 'persona-default', 'first', 'First', 'First movie')",
        ):
            conn.execute(statement, ("one",))
            with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
                conn.execute(statement, ("two",))


def test_health_endpoint_respects_bearer_token(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="secret-token"))
    client = TestClient(app)
    unauth = client.get("/api/v1/health")
    assert unauth.status_code == 200
    assert unauth.json()["auth_required"] is True
    denied = client.get("/api/v1/auth/check")
    assert denied.status_code == 401
    allowed = client.get(
        "/api/v1/auth/check",
        headers={"Authorization": "Bearer secret-token"},
    )
    assert allowed.status_code == 200


def test_settings_read_the_environment_at_construction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("CINE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CINE_API_TOKEN", "configured")
    monkeypatch.setenv("CINE_HOST", "0.0.0.0")
    monkeypatch.setenv("CINE_PORT", "9000")
    settings = Settings()
    assert settings.data_dir == tmp_path
    assert settings.api_token == "configured"
    assert (settings.host, settings.port) == ("0.0.0.0", 9000)
    local = Settings(data_dir=tmp_path / "local", api_token=None, host="localhost", port=8000)
    assert local.data_dir == tmp_path / "local"
    assert local.api_token is None
    assert (local.host, local.port) == ("localhost", 8000)


def test_local_access_without_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CINE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("CINE_API_TOKEN", raising=False)
    monkeypatch.delenv("CINE_HOST", raising=False)
    monkeypatch.delenv("CINE_PORT", raising=False)
    app = create_app()
    assert app.state.settings.host == "127.0.0.1"
    assert app.state.settings.port == 8765
    assert app.state.db.db_path == tmp_path / "data" / "cine.db"
    assert app.state.db.db_path.is_file()
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 200
        health = response.json()
        assert health["status"] == "ok"
        assert health["version"] == "0.1.0"
        assert health["auth_required"] is False
        assert health["capabilities"]["fts5"] is True
        assert client.get("/api/v1/auth/check").status_code == 200


def test_auth_requires_exact_bearer_header(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, api_token="expected")
    with TestClient(create_app(settings)) as client:
        for auth in ("expected", "bearer expected", "Bearer  expected", "Bearer wrong"):
            response = client.get("/api/v1/auth/check", headers={"Authorization": auth})
            assert response.status_code == 401


def test_main_app_wires_mcp_health_auth_and_orchestrator(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="mcp-secret"))
    assert app.state.chat_orchestrator.tool_manager is app.state.mcp_manager
    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["capabilities"]["tools_ready"] is True
        assert health["capabilities"]["mcp_enabled_count"] == 0
        assert client.get("/api/v1/mcp/presets").status_code == 401
        authed = client.get(
            "/api/v1/mcp/presets",
            headers={"Authorization": "Bearer mcp-secret"},
        )
        assert authed.status_code == 200
        assert any(p["id"] == "dsh-free-search" for p in authed.json()["presets"])


def test_ws_query_and_header_tokens() -> None:
    settings = Settings(api_token="expected")
    assert verify_ws_token("expected", settings)
    assert verify_ws_token("Bearer expected", settings)
    assert not verify_ws_token(None, settings)
    assert not verify_ws_token("wrong", settings)
    assert not verify_ws_token("Bearer wrong", settings)
    assert not verify_ws_token("错", settings)
    assert verify_ws_token(None, Settings(api_token=""))


def test_startup_warns_when_exposed_without_auth(tmp_path: Path, caplog) -> None:
    create_app(Settings(data_dir=tmp_path, host="0.0.0.0", api_token=""))
    assert "CINE_API_TOKEN" in caplog.text
    assert "0.0.0.0" in caplog.text


def test_cors_allows_local_dev_but_not_arbitrary_origins(tmp_path: Path) -> None:
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        for origin, allowed in (("http://localhost:5173", True), ("https://other.test", False)):
            response = client.options(
                "/api/v1/auth/check",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Authorization",
                },
            )
            assert (response.headers.get("access-control-allow-origin") == origin) is allowed


def test_media_ref_round_trips_spec_and_accepts_partial_movie_metadata() -> None:
    data = {
        "media_key": "tmdb:tv:1399", "media_type": "tv", "title": "权力的游戏",
        "original_title": "Game of Thrones", "year": 2011, "tmdb_id": 1399,
        "imdb_id": "tt0944947", "douban_id": "3016187", "season": 1, "episode": 4,
        "source_ref": {"site_key": "optional-webhtv-site", "vod_id": "optional-vod-id"},
    }
    media = MediaRef.model_validate(data)
    assert isinstance(media.source_ref, SourceRef)
    assert media.model_dump() == data
    movie = MediaRef(media_key="douban:movie:1292052", media_type="movie", title="肖申克的救赎")
    assert movie.source_ref is None
    with pytest.raises(ValidationError):
        MediaRef.model_validate({**data, "source_ref": "bad"})


def test_avatar_command_validates_emotions_and_intensity() -> None:
    command = {
        "emotion": "amused", "intensity": 0.75, "gesture": "nod",
        "look_at": "screen", "speaking": True,
    }
    assert AvatarCommand.model_validate(command).model_dump() == command
    for emotion in (
        "neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy"
    ):
        assert AvatarCommand(emotion=emotion).emotion == emotion
    with pytest.raises(ValidationError):
        AvatarCommand(emotion="unknown")
    with pytest.raises(ValidationError):
        AvatarCommand(intensity=1.1)


def test_ws_envelope_requires_an_object_payload() -> None:
    data = {"type": "chat.send", "id": "m1", "ts": 1, "payload": {"text": "你好"}}
    assert WsEnvelope.model_validate(data).model_dump() == data
    with pytest.raises(ValidationError):
        WsEnvelope.model_validate({**data, "payload": ["text"]})
