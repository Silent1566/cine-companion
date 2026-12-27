import io
import json
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db.database import Database
from app.plugins.manager import PluginManager
from app.api.rest_plugins import router


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "test.db")
    database.initialize()
    return database


@pytest.fixture
def manager(db, tmp_path):
    return PluginManager(db, tmp_path)


@pytest.fixture
def client(manager):
    app = FastAPI()
    app.state.plugin_manager = manager
    app.include_router(router)
    with TestClient(app) as test_client:
        yield test_client


def manifest(**extra):
    return json.dumps({"id": "fixture", "name": "Fixture", "version": "1", **extra})


def archive(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as package:
        for name, content in files.items():
            package.writestr(name, content)
    return buf.getvalue()


async def test_catalog_and_trivia_lifecycle(manager, db, tmp_path):
    catalog = {item["id"]: item for item in manager.list_catalog()}
    assert set(catalog) == {"cinema-trivia", "director-persona-pack", "bangumi-acg-source", "windows-sapi-voice"}
    assert all(item["official"] and not item["installed"] for item in catalog.values())
    assert catalog["cinema-trivia"]["contribution_kinds"] == ["tools", "watch_hooks"]
    assert not manager.list_installed()
    plugin = manager.install_from_catalog("cinema-trivia", enable=False)
    assert not plugin.enabled and not manager.list_tool_specs()
    assert not await manager.run_watch_hooks("before_chat_prompt", {})
    manager.set_enabled(plugin.id, True)
    manager.update_settings(plugin.id, {"tone": "专业"})
    manager = PluginManager(db, tmp_path)
    spec, = manager.list_tool_specs()
    assert spec.qualified_name == "plugin__cinema-trivia__get_cinema_trivia"
    assert spec.server_id == "plugin:cinema-trivia" and spec.server_name == f"插件·{plugin.name}"
    assert "title" in spec.input_schema["properties"]
    result = await manager.execute_tool(spec.qualified_name, {"title": "盗梦空间"})
    assert result.ok and not result.is_error and "旋转" in result.text and "专业" in result.text
    assert (await manager.execute_tool(spec.qualified_name, {"title": "未知影片"})).text != result.text
    snippet, = await manager.run_watch_hooks("before_chat_prompt", {"media_title": "盗梦空间"})
    assert "剧透" in snippet and "幕后" in snippet
    assert not await manager.run_watch_hooks("on_watch_state", {})
    manager.set_enabled(plugin.id, False)
    assert not manager.list_tool_specs()
    assert (await manager.execute_tool(spec.qualified_name, {})).is_error
    assert not await manager.run_watch_hooks("before_chat_prompt", {})
    manager.uninstall(plugin.id)
    assert not PluginManager(db, tmp_path).list_installed()
    assert manager.install_from_catalog(plugin.id).enabled


def test_persona_sync_does_not_cascade_delete_user_data(manager, db):
    plugin = manager.install_from_catalog("director-persona-pack", enable=False)
    pid = "plugin-persona-laozhou"
    with closing(db.connect()) as conn:
        assert not conn.execute("SELECT 1 FROM personas WHERE id=?", (pid,)).fetchone()
        manager.set_enabled(plugin.id, True)
        row = conn.execute("SELECT * FROM personas WHERE id=?", (pid,)).fetchone()
        assert row["name"] == "老周 · 胶片影评人" and row["speaking_style"]
        assert row["tts_voice"] == "zh-CN-YunxiNeural" and row["avatar_asset_id"] == "builtin-default-3d"
        with conn:
            conn.execute("UPDATE personas SET user_nickname='小友' WHERE id=?", (pid,))
            conn.execute("INSERT INTO messages(id,persona_id,session_id,role,content) "
                         "VALUES ('m',?,'s','user','你好')", (pid,))
            conn.execute("INSERT INTO memories(id,persona_id,kind,summary) "
                         "VALUES ('a',?,'fact','喜欢老电影')", (pid,))
        manager.set_enabled(plugin.id, False)
        assert conn.execute("SELECT 1 FROM personas WHERE id=?", (pid,)).fetchone()
        manager.set_enabled(plugin.id, True)
        manager.uninstall(plugin.id)
        assert conn.execute("SELECT user_nickname FROM personas WHERE id=?", (pid,)).fetchone()[0] == "小友"
        assert conn.execute("SELECT content FROM messages WHERE persona_id=?", (pid,)).fetchone()[0] == "你好"
        assert conn.execute("SELECT summary FROM memories WHERE persona_id=?", (pid,)).fetchone()[0] == "喜欢老电影"


def test_upload_settings_redaction_and_preservation(client, manager, tmp_path):
    path = "/api/v1/plugins"
    schema = [{"key": "credential", "type": "secret"}, {"key": "count", "type": "number", "default": 3}]
    data = archive({"release/manifest.json": manifest(settings_schema=schema), "release/plugin.py": ""})
    assert client.post(f"{path}/upload", files={"file": ("release.zip", data)}).status_code == 422
    uploaded = client.post(f"{path}/upload?trusted=true", files={"file": ("release.zip", data)})
    assert uploaded.status_code == 200 and uploaded.json()["source_type"] == "zip_upload"
    assert uploaded.json()["settings"]["count"] == 3
    target = tmp_path / "plugins" / "fixture"
    assert (target / "manifest.json").is_file() and (target / "plugin.py").is_file()
    secret = "fixture-value-1234"
    for value in (secret, "", "****", "****1234"):
        saved = client.put(f"{path}/fixture/settings", json={"settings": {"credential": value}})
        assert saved.json()["settings"] == {"credential": "****1234", "count": 3}
        assert secret not in saved.text
    assert secret not in client.post(f"{path}/reload").text
    assert secret not in client.get(path).text
    assert manager.list_installed()[0].settings["credential"] == secret
    assert client.delete(f"{path}/fixture").json() == {"deleted": True, "id": "fixture"}
    assert not target.exists() and not manager.list_installed()


@pytest.mark.parametrize("name", ["../escape", "sub/../escape", r"..\escape", "/escape", "D:/escape"])
def test_zip_rejects_unsafe_paths_even_with_valid_manifest(manager, name):
    with pytest.raises(ValueError):
        manager.install_from_zip(archive({"manifest.json": manifest(), name: "bad"}))
    assert not manager.list_installed()


def test_root_zip_stages_files_and_redacts_bundled_secret(manager):
    schema = [{"key": "credential", "type": "secret", "default": "bundled-value"}]
    plugin = manager.install_from_zip(archive({"manifest.json": manifest(settings_schema=schema)}))
    assert (Path(plugin.install_dir) / "manifest.json").exists()
    assert "bundled-value" not in json.dumps(plugin.to_api_dict())
    assert plugin.to_api_dict()["settings"]["credential"] == "****alue"


def test_zip_rejects_links_oversize_ambiguous_root_and_invalid_entrypoint(manager):
    link = zipfile.ZipInfo("link")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    for files in (
        {"manifest.json": manifest(), link: "outside"},
        {"manifest.json": manifest(), "large": b"X" * (10 * 1024 * 1024)},
        {"a/manifest.json": manifest(), "b/manifest.json": manifest()},
        {"manifest.json": manifest(entrypoint="../bad.py")},
        {"manifest.json": manifest(permissions=["unknown"])},
        {"manifest.json": manifest(settings_schema=[{"key": "pin", "type": "secret", "default": 123456}])},
    ):
        with pytest.raises(ValueError):
            manager.install_from_zip(archive(files))
    with pytest.raises(ValueError):
        manager.install_from_zip(b"not a zip")
    assert not manager.list_installed()


def test_broken_catalog_code_is_not_loaded_until_enabled_and_can_recover(db, tmp_path):
    folder = tmp_path / "catalog" / "bundle"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(manifest(tools=[{"name": "demo"}]))
    (folder / "plugin.py").write_text("raise RuntimeError('private details')")
    manager = PluginManager(db, tmp_path, builtin_dir=folder.parent)
    item, = manager.list_catalog()
    plugin = manager.install_from_catalog(item["id"], enable=False)
    assert not plugin.load_error
    enabled = manager.set_enabled(plugin.id, True)
    assert enabled.load_error and "private details" not in enabled.load_error
    assert not manager.list_tool_specs()
    (Path(plugin.install_dir) / "plugin.py").write_text("def demo(arguments, ctx): return 'ready'")
    manager.reload()
    assert not manager.list_installed()[0].load_error
    assert manager.list_tool_specs()[0].name == "demo"


async def test_local_dir_sync_async_timeout_and_hook_isolation(manager, tmp_path):
    folder = tmp_path / "source"
    folder.mkdir()
    tools = [{"name": name} for name in ("blocking", "slow", "broken")]
    hooks = [{"event": "before_chat_prompt", "handler": name} for name in ("slow", "broken", "empty", "notice")]
    (folder / "manifest.json").write_text(manifest(
        permissions=["watch_context"], contributes={"tools": tools, "watch_hooks": hooks},
    ))
    source = folder / "plugin.py"
    source.write_text("""
import asyncio, time
def blocking(args, ctx):
    time.sleep(0.1)
    return "late"
async def slow(args, ctx):
    await asyncio.sleep(0.1)
    return "late"
def broken(args, ctx):
    raise ValueError("private")
def empty(args, ctx):
    return "  "
async def notice(payload, ctx):
    return "  title: " + payload["media_title"]
""")
    plugin = manager.install_from_dir(folder)
    assert Path(plugin.install_dir) == tmp_path / "plugins" / plugin.id
    source.unlink()
    manager.reload()
    assert len(manager.list_tool_specs()) == 3
    for name in ("blocking", "slow", "broken"):
        # Only the two slow handlers test the deadline. Thread scheduling is not a plugin failure.
        timeout = 1.0 if name == "broken" else 0.02
        result = await manager.execute_tool(f"plugin__fixture__{name}", {}, timeout_seconds=timeout)
        assert not result.ok and result.is_error and "private" not in result.text
        assert ("超时" in result.text) == (name != "broken")
    snippets = await manager.run_watch_hooks("before_chat_prompt", {"media_title": "Cinema"}, timeout_seconds=0.04)
    assert snippets == ["title: Cinema"]
    manager.uninstall(plugin.id)
    assert (folder / "manifest.json").exists() and not Path(plugin.install_dir).exists()


async def test_bangumi_lookup_uses_timeout_header_and_sanitizes_network_errors(manager, monkeypatch):
    plugin = manager.install_from_catalog("bangumi-acg-source")
    assert plugin.manifest.media_sources == ("bangumi",)
    manager.update_settings(plugin.id, {"user_agent": "Fixture/1.0"})
    requests = []

    async def send(self, request, **kwargs):
        requests.append(request)
        if len(requests) > 1:
            raise httpx.ReadTimeout("private details")
        return httpx.Response(200, request=request, json={
            "results": 1, "list": [{"id": 42, "name_cn": "星海", "name": "Stars", "air_date": "2011-05-01"}],
        })

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    tool = "plugin__bangumi-acg-source__search_bangumi"
    result = await manager.execute_tool(tool, {"keyword": "星/海"})
    assert result.ok and "星海" in result.text and "https://bgm.tv/subject/42" in result.text
    req, = requests
    assert str(req.url) == "https://api.bgm.tv/search/subject/%E6%98%9F%2F%E6%B5%B7?responseGroup=small"
    assert req.headers["User-Agent"] == "Fixture/1.0" and req.extensions["timeout"]["read"] == 8.0
    error = await manager.execute_tool(tool, {"keyword": "test"})
    assert "Bangumi" in error.text and "private details" not in error.text


def test_rest_catalog_install_and_runtime_counts(client):
    path = "/api/v1/plugins"
    assert len(client.get(f"{path}/catalog").json()["catalog"]) == 4
    assert client.post(f"{path}/install", json={}).status_code == 422
    response = client.post(f"{path}/install", json={"catalog_id": "cinema-trivia", "enable": False})
    assert not response.json()["enabled"]
    assert client.post(f"{path}/cinema-trivia/enable").json()["enabled"]
    active = client.get(path).json()
    assert active["tool_count"] == active["hook_count"] == 1
    item = next(c for c in client.get(f"{path}/catalog").json()["catalog"] if c["id"] == "cinema-trivia")
    assert item["installed"] and item["enabled"]
    assert not client.post(f"{path}/cinema-trivia/disable").json()["enabled"]
    state = client.post(f"{path}/reload").json()
    assert state["tool_count"] == state["hook_count"] == 0
    assert client.delete(f"{path}/unknown").status_code == 404
    assert client.post(f"{path}/upload", files={"file": ("bad.zip", b"bad")}).status_code in {400, 422}


def test_community_review_binds_package_and_version_before_execution(client, tmp_path, manager):
    api = "/api/v1/plugins"
    package = tmp_path / "community-plugins" / "fixture"
    package.mkdir(parents=True)
    marker = tmp_path / "ran"
    code = f"from pathlib import Path\nPath({str(marker)!r}).touch()"
    (package / "plugin.py").write_text(code)
    manifest_file = package / "manifest.json"

    def entry():
        return next(i for i in client.get(f"{api}/catalog").json()["catalog"] if i["id"] == "fixture")

    manifest_file.write_text(manifest(api_version="2"))
    assert not entry()["compatible"]
    assert client.post(f"{api}/install", json={"local_dir": str(package), "trusted": True}).status_code == 422
    manifest_file.write_text(manifest())
    item = entry()
    assert item["compatible"] and not item["official"]
    assert not marker.exists() and not manager.list_installed()
    body = {"catalog_id": "fixture", "digest": item["digest"]}
    assert client.post(f"{api}/install", json=body).status_code == 422
    assert client.post(f"{api}/install", json={"local_dir": str(package)}).status_code == 422
    body["trusted"] = True
    (package / "plugin.py").write_text(code + "\n# changed")
    assert client.post(f"{api}/install", json=body).status_code == 422
    assert not marker.exists() and not manager.list_installed()
    body["digest"] = entry()["digest"]
    assert client.post(f"{api}/install", json=body).status_code == 200
    assert marker.exists()
    manifest_file.write_text(manifest(version="2"))
    assert entry()["update_available"]
    body["digest"] = entry()["digest"]
    assert client.post(f"{api}/fixture/update", json=body).json()["version"] == "2"
    assert not entry()["update_available"]
    assert client.post(f"{api}/fixture/update", json=body).status_code == 422
    assert client.delete(f"{api}/fixture").status_code == 200
    assert package.exists() and not (tmp_path / "plugins" / "fixture").exists()


def test_reviewed_package_cannot_change_silently_before_enable_or_restart(manager, db, tmp_path):
    plugin = manager.install_from_zip(archive({
        "manifest.json": manifest(tools=[{"name": "say"}]),
        "plugin.py": "def say(payload, ctx): return 1",
    }), enable=False)
    marker = tmp_path / "ran"
    changed = Path(plugin.install_dir) / "plugin.py"
    changed.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\ndef say(payload, ctx): return 2")
    assert manager.set_enabled(plugin.id, True).load_error
    assert not PluginManager(db, tmp_path).list_tool_specs()
    assert not marker.exists()


def test_disabled_upgrade_rejects_invalid_python_without_executing_release(manager, tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    meta = source / "manifest.json"
    meta.write_text(manifest())
    (source / "plugin.py").write_text("pass")
    plugin = manager.install_from_dir(source, enable=False)
    meta.write_text(manifest(version="2"))
    (source / "plugin.py").write_text("def invalid(")
    with pytest.raises(ValueError, match="加载失败"):
        manager.update_from_dir(plugin.id, source)
    manager.reload()
    assert manager.list_installed()[0].version == "1"
    marker = tmp_path / "ran"
    (source / "plugin.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()")
    assert not manager.update_from_dir(plugin.id, source).enabled
    assert not marker.exists()
