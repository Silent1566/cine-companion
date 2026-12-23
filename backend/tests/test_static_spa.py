import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_spa_serves_index_without_hijacking_api_404(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><div id='root'></div>", encoding="utf-8")
    app = create_app(Settings(data_dir=tmp_path, static_dir=static_dir))
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert "<div id='root'>" in client.get("/memory-wall").text
    assert client.get("/api/v1/nonexistent").status_code == 404


def test_spa_keeps_ws_404_and_serves_assets(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("index", encoding="utf-8")
    (static_dir / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    client = TestClient(create_app(Settings(data_dir=tmp_path, static_dir=static_dir)))
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/ws/v1/nonexistent").status_code == 404


def test_spa_does_not_serve_files_outside_static_root(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("index", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    client = TestClient(create_app(Settings(data_dir=tmp_path, static_dir=static_dir)))
    assert client.get("/../secret.txt").text == "index"


def test_static_dir_reads_environment_variable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CINE_STATIC_DIR", str(tmp_path))
    assert Settings().static_dir == tmp_path
