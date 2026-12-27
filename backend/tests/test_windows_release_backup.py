import hashlib
import json
import sqlite3
from contextlib import closing
import zipfile
from pathlib import Path

import pytest

from app.db.database import MIGRATIONS, Database
from app.memory.store import MemoryStore


def make_database(path: Path) -> Database:
    database = Database(path)
    database.initialize()
    return database


def add_markers(database: Database, label: str) -> None:
    store = MemoryStore(database)
    store.add_memory("persona-default", "fact", f"{label} recall marker", "test-only memory")
    store.create_diary("persona-default", title=f"{label} diary marker", summary="test-only diary", highlights=["isolated"])


def test_backup_restore_preserves_memory_recall_and_diary(tmp_path: Path) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    source = make_database(tmp_path / "source.db")
    add_markers(source, "source")
    target = Database(tmp_path / "new target.db")
    archive = tmp_path / "backup.cinebackup"

    create_backup(source.db_path, archive)
    with zipfile.ZipFile(archive) as package:
        assert set(package.namelist()) == {"manifest.json", "cine.db"}
        manifest = json.loads(package.read("manifest.json"))
        assert manifest["format"] == "cine-companion-database-backup"
        assert manifest["format_version"] == 1
    restore_backup(archive, target.db_path)

    restored = MemoryStore(Database(target.db_path))
    assert [row["summary"] for row in restored.list_memories("persona-default", query="source recall marker")] == ["source recall marker"]
    assert [row["title"] for row in restored.list_diaries("persona-default")] == ["source diary marker"]
    assert len(restored.list_memories("persona-default")) == 1
    with closing(sqlite3.connect(target.db_path)) as connection, connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_corrupt_archive_is_rejected_without_touching_explicit_target(tmp_path: Path) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    source = make_database(tmp_path / "source.db")
    archive = tmp_path / "valid.cinebackup"
    create_backup(source.db_path, archive)
    corrupt = tmp_path / "corrupt.cinebackup"
    with zipfile.ZipFile(archive) as original, zipfile.ZipFile(corrupt, "w", zipfile.ZIP_DEFLATED) as output:
        output.writestr("manifest.json", original.read("manifest.json"))
        output.writestr("cine.db", b"not a sqlite database")

    target = make_database(tmp_path / "target.db")
    add_markers(target, "keep target")
    before = target.db_path.read_bytes()
    with pytest.raises(BackupError):
        restore_backup(corrupt, target.db_path)
    with pytest.raises(BackupError, match="already exists"):
        restore_backup(archive, target.db_path)
    assert target.db_path.read_bytes() == before
    assert [row["summary"] for row in MemoryStore(Database(target.db_path)).list_memories("persona-default")] == ["keep target recall marker"]


def test_backup_rejects_foreign_key_damage_and_preserves_existing_output(tmp_path: Path) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    database = make_database(tmp_path / "source.db")
    with closing(sqlite3.connect(database.db_path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("INSERT INTO messages(id, persona_id, session_id, role, content) VALUES (?, ?, ?, ?, ?)", ("orphan", "missing-persona", "test", "user", "temporary"))
    archive = tmp_path / "must-not-exist.cinebackup"
    with pytest.raises(BackupError, match="foreign key"):
        create_backup(database.db_path, archive)
    assert not archive.exists()

    valid = make_database(tmp_path / "valid.db")
    occupied = tmp_path / "occupied.cinebackup"
    occupied.write_bytes(b"keep existing bytes")
    with pytest.raises(BackupError, match="already exists"):
        create_backup(valid.db_path, occupied)
    assert occupied.read_bytes() == b"keep existing bytes"


def test_restore_upgrades_old_schema_in_private_staging_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    import app.db.database as database_module

    old_migrations = tmp_path / "old-migrations"
    old_migrations.mkdir()
    initial = MIGRATIONS / "001_initial.sql"
    (old_migrations / initial.name).write_bytes(initial.read_bytes())
    monkeypatch.setattr(database_module, "MIGRATIONS", old_migrations)
    old = Database(tmp_path / "old.db")
    old.initialize()
    with closing(sqlite3.connect(old.db_path)) as connection, connection:
        connection.execute("INSERT INTO memories(id, persona_id, kind, summary, search_tokens) VALUES (?, ?, ?, ?, ?)", ("old-memory", "persona-default", "fact", "legacy recall marker", "legacy recall marker"))
        connection.execute("INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens) VALUES (?, ?, ?, ?, ?)", ("old-memory", "persona-default", "legacy recall marker", "", "legacy recall marker"))
        connection.execute("INSERT INTO watch_diaries(id, persona_id, media_ref_json, title, watched_date) VALUES (?, ?, ?, ?, ?)", ("old-diary", "persona-default", "{}", "legacy diary marker", "2026-12-25"))
    monkeypatch.setattr(database_module, "MIGRATIONS", MIGRATIONS)
    original = old.db_path.read_bytes()
    archive = tmp_path / "old.cinebackup"
    create_backup(old.db_path, archive)
    target = tmp_path / "restored.db"

    restore_backup(archive, target)

    assert old.db_path.read_bytes() == original
    restored = MemoryStore(Database(target))
    assert [row["summary"] for row in restored.list_memories("persona-default", query="legacy recall")] == ["legacy recall marker"]
    assert [row["title"] for row in restored.list_diaries("persona-default")] == ["legacy diary marker"]
    with closing(sqlite3.connect(target)) as connection, connection:
        versions = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
        assert {path.name for path in MIGRATIONS.glob("*.sql")} <= versions
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert {row[0] for row in connection.execute("SELECT id FROM personas")} == {
            "persona-default", "persona-male", "persona-pet",
        }


def test_backup_rejects_unknown_schema_version(tmp_path: Path) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    database = make_database(tmp_path / "source.db")
    with closing(sqlite3.connect(database.db_path)) as connection, connection:
        connection.execute("INSERT INTO schema_migrations(version) VALUES (?)", ("999_future.sql",))
    with pytest.raises(BackupError, match="unsupported"):
        create_backup(database.db_path, tmp_path / "future.cinebackup")


def test_related_records_and_fts_round_trip_without_credentials(tmp_path: Path) -> None:
    from app.db.backup import create_backup, restore_backup

    db = make_database(tmp_path / "source.db")
    store = MemoryStore(db)
    old = store.add_memory("persona-default", "fact", "forgotten")
    new = store.add_memory("persona-default", "fact", "active")
    store.supersede(old["id"], new["id"])
    media = json.dumps({"title": "Movie", "source_ref": {"site_key": "private-site"}})
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO provider_configs(slot,provider,api_key_ref) VALUES ('chat','test','private-key')")
        conn.execute("INSERT INTO watch_sessions(id,persona_id,client_type,media_ref_json) "
                     "VALUES ('s','persona-default','web_local',?)", (media,))
        conn.execute("INSERT INTO watch_session_participants(watch_session_id,persona_id) VALUES ('s','persona-male')")
        conn.execute("INSERT INTO watch_diaries(id,persona_id,watch_session_id,media_ref_json,title,watched_date) "
                     "VALUES ('entry','persona-male','s',?,'Movie','2026-12-25')", (media,))
        archive = tmp_path / "history.cinebackup"
        conn.commit()
        create_backup(db.db_path, archive)  # include committed WAL while the writer is still open

    with zipfile.ZipFile(archive) as package:
        snapshot = package.read("cine.db")
        assert b"private-site" not in snapshot and b"private-key" not in snapshot
    target = restore_backup(archive, tmp_path / "restored.db")
    restored = MemoryStore(Database(target))
    assert restored.get_memory(old["id"])["superseded_by"] == new["id"]
    assert not restored.list_memories("persona-default", query="forgotten")
    assert restored.list_memories("persona-default", query="active")[0]["id"] == new["id"]
    diary = restored.list_diaries("persona-male")[0]
    assert diary["watch_session_id"] == "s" and diary["media_ref"] == {"title": "Movie"}


@pytest.mark.parametrize("damage", ["format", "digest", "extra", "sqlite", "schema", "orphan", "owner", "cycle"])
def test_restore_checks_repacked_archive_before_publishing(tmp_path: Path, damage: str) -> None:
    from app.db.backup import BackupError, create_backup, restore_backup

    db = make_database(tmp_path / "seed.db")
    add_markers(db, "source")
    original = create_backup(db.db_path, tmp_path / "original.cinebackup")
    payload = tmp_path / "payload.db"
    with zipfile.ZipFile(original) as package:
        manifest = json.loads(package.read("manifest.json"))
        payload.write_bytes(package.read("cine.db"))
    if damage == "sqlite":
        payload.write_bytes(b"not sqlite")
    elif damage == "format":
        manifest["format_version"] = 99
    elif damage in ("schema", "orphan", "owner", "cycle"):
        with closing(sqlite3.connect(payload)) as conn, conn:
            if damage == "schema":
                conn.execute("INSERT INTO schema_migrations(version) VALUES ('999_future.sql')")
                manifest["schema_versions"].append("999_future.sql")
            elif damage == "orphan":
                conn.execute("UPDATE memories SET persona_id='absent'")
            elif damage == "owner":
                conn.execute("INSERT INTO watch_sessions(id,persona_id,client_type,media_ref_json) "
                             "VALUES ('s','persona-male','web_local','{}')")
                conn.execute("UPDATE watch_diaries SET watch_session_id='s'")
            else:
                conn.execute("UPDATE memories SET superseded_by=id")
    raw = payload.read_bytes()
    manifest["database_size"] = len(raw)
    manifest["database_sha256"] = "0" * 64 if damage == "digest" else hashlib.sha256(raw).hexdigest()
    damaged = tmp_path / "damaged.cinebackup"
    with zipfile.ZipFile(damaged, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        package.writestr("cine.db", raw)
        if damage == "extra":
            package.writestr("../outside", b"extra")
    fresh = tmp_path / "restore.db"
    with pytest.raises(BackupError):
        restore_backup(damaged, fresh)
    assert not fresh.exists() and not (tmp_path / "outside").exists()
    assert not list(tmp_path.glob(".cine-*/"))
