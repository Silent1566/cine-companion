"""No real data, shared static output, dependency installers or external services."""

import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from app.db.database import Database, MIGRATIONS
from app.memory.store import MemoryStore

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "scripts/build_windows_release.py"


def test_release_includes_local_trials_and_window_vision() -> None:
    from pathlib import Path
    import runpy

    root = Path(__file__).resolve().parents[2]
    modules = runpy.run_path(str(root / "scripts" / "build_windows_release.py"))["MODULES"]
    for package, module in (("local_ai/", "trials"), ("watch/", "vision"), ("watch/", "local_ocr")):
        assert module in modules[package].split()


def test_release_allowlist_ignores_private_inputs_and_existing_artifacts(tmp_path: Path) -> None:
    builder = runpy.run_path(str(BUILDER))
    build = builder["build"]
    for name in builder["RUNTIME_FILES"]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("runtime", encoding="utf-8")
    for name in (".env", "data/cine.db", "backend/.venv/python.exe", "backend/static/private.js",
                 "backend/app/logs/error.log", "backend/app/db/secrets.py", "backend/app/.env",
                 "backend/app/weights/model.gguf", "backend/app/db/migrations/scratch.sql",
                 "frontend/public/source.json", "scripts/private.ps1", "docs/private.md"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("excluded", encoding="utf-8")

    def fake_vite(root: Path, stage: Path) -> None:
        assert root == tmp_path and stage.is_relative_to(tmp_path)
        (stage / "assets").mkdir(parents=True)
        for name in ("index.html", "assets/index-abcd.js", "assets/index-abcd.css"):
            (stage / name).write_text("static", encoding="utf-8")

    result = build(tmp_path, "Release-test", fake_vite)
    files = {p.relative_to(result).as_posix() for p in result.rglob("*") if p.is_file()}
    assert files == set(builder["RUNTIME_FILES"]) | {
        "backend/static/index.html", "backend/static/assets/index-abcd.js", "backend/static/assets/index-abcd.css",
    }
    assert all((result / p).read_text() != "excluded" for p in files)
    with pytest.raises(FileExistsError):
        build(tmp_path, "Release-test", fake_vite)
    assert (result / "backend/static/index.html").read_text() == "static"
    with pytest.raises(ValueError):
        build(tmp_path, "../data", fake_vite)

    def unsafe_vite(root: Path, stage: Path) -> None:
        fake_vite(root, stage)
        (stage / "assets/index-abcdXjs").write_text("excluded")

    with pytest.raises(ValueError):
        build(tmp_path, "Release-unsafe", unsafe_vite)
    assert not (result.parent / "Release-unsafe").exists()


def test_vite_stages_only_runtime_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frontend = tmp_path / "frontend"
    for name in ("api", "avatar/portraits", "components", "pages", "stores", "voice", "watch"):
        (frontend / "src" / name).mkdir(parents=True)
    for name in ("index.html", "vite.config.ts", "tsconfig.json", "package.json", "node_modules/vite/bin/vite.js",
                 "src/main.tsx", "src/components/Panel.css", "src/components/Panel.test.tsx", "src/privateXts",
                 "public/private.json", ".env.production"):
        path = frontend / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setenv("VITE_PRIVATE", "never-ship")
    output = tmp_path / "dist"

    def inspect_vite(args, *, cwd, env, check):
        assert cwd.is_relative_to(frontend) and cwd != frontend
        assert args[-1] == output and check and "VITE_PRIVATE" not in env
        assert {path.relative_to(cwd).as_posix() for path in cwd.rglob("*") if path.is_file()} == {
            "index.html", "vite.config.ts", "tsconfig.json", "package.json", "src/main.tsx", "src/components/Panel.css",
        }
        output.mkdir()

    monkeypatch.setattr(subprocess, "run", inspect_vite)
    runpy.run_path(str(BUILDER))["_vite"](tmp_path, output)
    assert output.is_dir() and not list(frontend.glob(".windows-stage-*"))


@pytest.mark.skipif(not shutil.which("pwsh"), reason="PowerShell 7 required")
def test_windows_commands_require_explicit_target_and_round_trip(tmp_path: Path) -> None:
    source = Database(tmp_path / "sample data" / "cine.db")
    source.initialize()
    store = MemoryStore(source)
    store.add_memory("persona-default", "fact", "history")
    store.create_diary("persona-default", title="diary")
    archive = tmp_path / "private history.cinebackup"
    target = tmp_path / "new data" / "cine.db"
    target.parent.mkdir()
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "USERPROFILE") if key in os.environ}
    env["CINE_DATA_DIR"] = str(tmp_path / "ambient")

    def run(*args: str | Path) -> subprocess.CompletedProcess:
        return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", ROOT / "scripts/windows.ps1",
                               *args, "-Python", sys.executable], cwd=tmp_path, env=env,
                              capture_output=True, timeout=30)

    result = run("backup", "-Database", source.db_path, "-Archive", archive)
    assert result.returncode == 0, result.stderr
    assert run("restore", "-Archive", archive).returncode != 0
    assert not (tmp_path / "ambient").exists()
    result = run("restore", "-Archive", archive, "-TargetDatabase", target)
    assert result.returncode == 0, result.stderr
    assert run("restore", "-Archive", archive, "-TargetDatabase", target).returncode != 0
    restored = MemoryStore(Database(target))
    assert restored.list_memories("persona-default", query="history")[0]["summary"] == "history"
    assert restored.list_diaries("persona-default")[0]["title"] == "diary"


@pytest.mark.skipif(not os.environ.get("CINE_TEST_WINDOWS_RELEASE"), reason="pass an isolated Release directory")
def test_built_release_boots_and_upgrades_only_a_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.db.database as module

    release = Path(os.environ["CINE_TEST_WINDOWS_RELEASE"]).resolve(strict=True)
    assert release.parent == ROOT / ".windows-release"
    assert (release / "backend/static/index.html").is_file()
    assert not (release / "data").exists() and not (release / "backend/.venv").exists()
    old_scripts = tmp_path / "legacy"
    old_scripts.mkdir()
    shutil.copyfile(MIGRATIONS / "001_initial.sql", old_scripts / "001_initial.sql")
    monkeypatch.setattr(module, "MIGRATIONS", old_scripts)
    old = Database(tmp_path / "v1.db")
    old.initialize()
    with closing(old.connect()) as conn, conn:
        conn.execute("INSERT INTO memories(id,persona_id,kind,summary) VALUES ('m','persona-default','fact','upgrade')")
    before = old.db_path.read_bytes()
    private = tmp_path / "private"
    private.mkdir()
    shutil.copyfile(old.db_path, private / "cine.db")  # fixture has no open connections
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if key in os.environ}
    env["CINE_DATA_DIR"] = str(private)
    smoke = """
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app
app = create_app()
assert app.state.db.db_path.parent == Path(__import__("os").environ["CINE_DATA_DIR"])
assert app.state.memory_store.list_memories("persona-default", query="upgrade")[0]["id"] == "m"
with TestClient(app) as client:
    assert client.get("/api/v1/health").json()["status"] == "ok"
    assert client.get("/").content == Path("static/index.html").read_bytes()
    for asset in Path("static/assets").glob("*"):
        assert client.get("/assets/" + asset.name).content == asset.read_bytes()
"""
    subprocess.run([sys.executable, "-E", "-B", "-c", smoke], cwd=release / "backend", env=env, check=True, timeout=45)
    assert old.db_path.read_bytes() == before
    with closing(sqlite3.connect(private / "cine.db")) as conn:
        applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        assert {path.name for path in MIGRATIONS.glob("*.sql")} <= applied
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
