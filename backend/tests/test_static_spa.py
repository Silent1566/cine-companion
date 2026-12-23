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


def test_spa_excluded_paths_keep_method_and_redirect_semantics(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("index", encoding="utf-8")
    client = TestClient(create_app(Settings(data_dir=tmp_path, static_dir=static_dir)), follow_redirects=False)
    assert client.post("/api/v1/nonexistent").status_code == 404
    assert client.delete("/ws/v1/nonexistent").status_code == 404
    assert client.get("/api/v1/nonexistent").status_code == 404
    assert client.get("/api/v1/health/").status_code == 307


def test_spa_rejects_raw_and_encoded_traversal(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("index", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    app = create_app(Settings(data_dir=tmp_path, static_dir=static_dir))
    client = TestClient(app)
    assert "secret" not in client.get("/%2e%2e/secret.txt").text
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http", "path": "/../secret.txt", "raw_path": b"/../secret.txt", "query_string": b"", "headers": [(b"host", b"testserver")], "client": ("testclient", 50000), "server": ("testserver", 80)}
    messages = []
    sent = False
    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.disconnect"}
    async def send(message):
        messages.append(message)
    import asyncio
    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in messages)
    assert b"secret" not in body


def test_spa_does_not_serve_escaping_index_symlink(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    outside = tmp_path / "outside.html"
    outside.write_text("secret-index", encoding="utf-8")
    try:
        (static_dir / "index.html").symlink_to(outside)
    except (OSError, NotImplementedError):
        import pytest
        pytest.skip("symlinks unavailable")
    client = TestClient(create_app(Settings(data_dir=tmp_path, static_dir=static_dir)))
    assert client.get("/").status_code == 404
