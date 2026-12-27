"""Offline memory/diary transfer. Never execute SQL from an archive or replace a DB."""

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import zipfile
import zlib
from contextlib import closing, contextmanager
from pathlib import Path

from app.db.database import MIGRATIONS, Database
from app.memory.store import MemoryStore

FORMAT = "cine-companion-database-backup"
MAX_BYTES = 2 * 1024**3
# Copy values only. Never import provider configs, plugin/MCP registrations, logs,
# messages, subtitles, media sources, paths, FTS shadow tables or external assets.
TABLES = {
    "personas": "id name tagline system_persona speaking_style watch_chattiness user_nickname "
                "avatar_asset_id tts_voice bond_stage total_watch_minutes completed_titles_count created_at updated_at",
    "watch_sessions": "id persona_id client_type media_ref_json status max_position_ms "
                      "duration_watched_ms proactive_mode started_at ended_at",
    "watch_session_participants": "watch_session_id persona_id role_order joined_at",
    "memories": "id persona_id kind summary detail media_ref_key importance embedding_json "
                "source_session_id created_at last_recalled_at recall_count superseded_by",
    "watch_diaries": "id persona_id watch_session_id media_ref_json title episode_label watched_date "
                     "summary highlights_json user_rating companion_rating companion_review created_at",
    "taste_traits": "id persona_id category label confidence evidence_count updated_at",
    "bond_milestones": "id persona_id code title description related_diary_id achieved_at",
}
MEDIA_KEYS = {"media_key", "media_type", "title", "original_title", "year", "tmdb_id",
              "imdb_id", "douban_id", "season", "episode", "episode_label"}


class BackupError(ValueError):
    """Invalid transfer; no destination file was published."""


def _check(conn: sqlite3.Connection) -> list[str]:
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise BackupError("SQLite integrity check failed")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise BackupError("SQLite foreign key check failed")
    known = sorted(p.name for p in MIGRATIONS.glob("*.sql"))
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    sql = [v for v in versions if v != "memory_search_tokens_v2"]
    if not sql or sql != known[:len(sql)]:
        raise BackupError("Missing or unsupported migration version")
    if conn.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view')").fetchone():
        raise BackupError("Unexpected database schema")
    return versions


def _check_ownership(conn: sqlite3.Connection) -> None:
    # A diary may belong to a secondary participant, not just the session owner.
    if conn.execute("""SELECT 1 FROM watch_diaries d JOIN watch_sessions s ON d.watch_session_id=s.id
        WHERE d.persona_id != s.persona_id AND NOT EXISTS (
            SELECT 1 FROM watch_session_participants p
            WHERE p.watch_session_id=s.id AND p.persona_id=d.persona_id)
        UNION ALL SELECT 1 FROM bond_milestones b JOIN watch_diaries d ON b.related_diary_id=d.id
        WHERE b.persona_id != d.persona_id
        UNION ALL SELECT 1 FROM memories m JOIN memories n ON m.superseded_by=n.id
        WHERE m.persona_id != n.persona_id LIMIT 1""").fetchone():
        raise BackupError("Invalid persona relationship")
    links = dict(conn.execute("SELECT id, superseded_by FROM memories WHERE superseded_by IS NOT NULL"))
    while links:
        current = next(iter(links))
        path = set()
        while current in links:
            path.add(current)
            current = links.pop(current)
        if current in path:
            raise BackupError("Circular memory replacement")


def _values(row: sqlite3.Row, avatars: set[str]) -> dict:
    values = dict(row)
    if "avatar_asset_id" in values and values["avatar_asset_id"] not in avatars:
        values["avatar_asset_id"] = "builtin-default-3d"
    if "media_ref_json" in values:
        media = json.loads(values["media_ref_json"])
        if not isinstance(media, dict):
            raise BackupError("Invalid media reference")
        values["media_ref_json"] = json.dumps({k: v for k, v in media.items() if k in MEDIA_KEYS},
                                              ensure_ascii=False, allow_nan=False)
    if "highlights_json" in values and not isinstance(json.loads(values["highlights_json"]), list):
        raise BackupError("Invalid diary highlights")
    return values


def _project(source: Path, output: Path, expected: list[str] | None = None) -> list[str]:
    """One read-only SQLite snapshot (including committed WAL); fresh trusted schema."""
    db = Database(output)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        src.row_factory = sqlite3.Row
        src.execute("PRAGMA trusted_schema=OFF")
        src.execute("BEGIN")
        versions = _check(src)
        if expected is not None and expected != versions:
            raise BackupError("Manifest does not match database migrations")
        db.initialize()
        with closing(db.connect()) as dest, dest:
            dest.execute("BEGIN")
            dest.execute("PRAGMA defer_foreign_keys=ON")
            if "003_builtin_companions.sql" in versions:
                dest.execute("DELETE FROM personas")  # respect deletions after the seed migration
            else:
                # Keep new companions from 003 unless the older DB already used their IDs.
                dest.execute("DELETE FROM personas WHERE id = 'persona-default'")
                dest.executemany("DELETE FROM personas WHERE id = ?", src.execute("SELECT id FROM personas"))
            avatars = {row[0] for row in dest.execute("SELECT id FROM avatar_assets")}
            for table, names in TABLES.items():
                if table == "watch_session_participants" and "005_watch_rooms.sql" not in versions:
                    continue
                columns = ",".join(names.split())
                placeholders = ",".join(":" + name for name in names.split())
                rows = src.execute(f"SELECT {columns} FROM {table} ORDER BY rowid")
                dest.executemany(f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
                                 (_values(row, avatars) for row in rows))
            _check_ownership(dest)
    MemoryStore(db)  # run the app's token migration and index active memories only
    with closing(sqlite3.connect(output)) as conn:
        if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise BackupError("Unable to consolidate WAL")
        return _check(conn)


@contextmanager
def _staging(destination: Path):
    if not destination.parent.is_dir():
        raise BackupError("Create the destination directory first")
    if any(os.path.lexists(str(destination) + suffix) for suffix in ("", "-wal", "-shm", "-journal")):
        raise BackupError("Destination or SQLite sidecar already exists")
    try:
        with tempfile.TemporaryDirectory(prefix=".cine-", dir=destination.parent) as folder:
            work = Path(folder)
            yield work
            # Same-volume hard link is atomic and fails if another writer won the race.
            os.link(work / "verified", destination)
    except BackupError:
        raise
    except (OSError, sqlite3.Error, ValueError, TypeError, zipfile.BadZipFile, zlib.error,
            RuntimeError, EOFError) as exc:
        raise BackupError("Invalid backup, incompatible database or destination unavailable") from exc


def create_backup(database_path: Path, backup_path: Path) -> Path:
    with _staging(backup_path) as work:
        snapshot = work / "cine.db"
        versions = _project(database_path.absolute(), snapshot)
        if snapshot.stat().st_size > MAX_BYTES:
            raise BackupError("Backup exceeds 2 GiB")
        with snapshot.open("rb") as data:
            digest = hashlib.file_digest(data, "sha256").hexdigest()
        manifest = {"format": FORMAT, "format_version": 1, "schema_versions": versions,
                    "database_sha256": digest, "database_size": snapshot.stat().st_size}
        with zipfile.ZipFile(work / "verified", "x", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            archive.write(snapshot, "cine.db")
    return backup_path


def restore_backup(backup_path: Path, target_database: Path) -> Path:
    with _staging(target_database) as work:
        snapshot = work / "cine.db"
        with zipfile.ZipFile(backup_path) as archive:
            if sorted(archive.namelist()) != ["cine.db", "manifest.json"]:
                raise BackupError("Unexpected archive members")
            if any(i.flag_bits & 1 or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                   for i in archive.infolist()):
                raise BackupError("Unsupported ZIP member")
            size = archive.getinfo("cine.db").file_size
            if not 0 < size <= MAX_BYTES or archive.getinfo("manifest.json").file_size > 16384:
                raise BackupError("Invalid backup size")
            meta = json.loads(archive.read("manifest.json").decode("utf-8"))
            if (not isinstance(meta, dict) or meta.get("format") != FORMAT
                    or type(meta.get("format_version")) is not int or meta["format_version"] != 1
                    or meta.get("database_size") != size or not isinstance(meta.get("schema_versions"), list)):
                raise BackupError("Unsupported backup format or version")
            digest = hashlib.sha256()
            with archive.open("cine.db") as src, snapshot.open("xb") as dest:
                while chunk := src.read(1024 * 1024):
                    digest.update(chunk)
                    dest.write(chunk)
            if snapshot.stat().st_size != size or digest.hexdigest() != meta.get("database_sha256"):
                raise BackupError("Backup checksum mismatch")
        _project(snapshot, work / "verified", meta["schema_versions"])
    return target_database


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    save = commands.add_parser("backup")
    save.add_argument("--database", required=True, type=Path)
    save.add_argument("--archive", required=True, type=Path)
    load = commands.add_parser("restore")
    load.add_argument("--archive", required=True, type=Path)
    load.add_argument("--target-database", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            print(create_backup(args.database, args.archive))
        else:
            print(restore_backup(args.archive, args.target_database))
    except BackupError as error:
        parser.error(str(error))
