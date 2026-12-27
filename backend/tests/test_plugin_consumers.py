import asyncio
import base64
import io
import json
import wave
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


class DefaultVoice:
    async def synthesize(self, text, voice):
        assert not voice.startswith("plugin:")
        return b"default-audio", "mp3"


def test_bangumi_catalog_install_drives_search_and_stops_after_disable(tmp_path, monkeypatch):
    requests = []

    async def send(self, request, **kwargs):
        requests.append(request.url.host)
        if request.url.host == "api.bgm.tv":
            return httpx.Response(200, request=request, json={"list": [
                {"id": 42, "name_cn": "星海", "name": "Stars", "type": 2, "air_date": "2011-05-01"},
                {"id": 43, "name": "Manga", "type": 1},
            ]})
        if request.url.host == "movie.douban.com":
            return httpx.Response(200, request=request, json=[{"id": "1", "title": "Built-in", "type": "tv"}])
        raise AssertionError(f"Unexpected host: {request.url.host}")

    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(create_app(Settings(data_dir=tmp_path), tts_override=DefaultVoice())) as client:
        def search():
            r = client.get("/api/v1/cine/search", params={"q": "星海", "media_type": "tv"})
            assert r.status_code == 200
            return {row["title"] for row in r.json()}

        prefix = "/api/v1/plugins"
        pid = "bangumi-acg-source"
        assert search() == {"Built-in"}
        assert client.post(f"{prefix}/install", json={"catalog_id": pid, "enable": False}).status_code == 200
        assert search() == {"Built-in"}
        assert client.post(f"{prefix}/{pid}/enable").status_code == 200
        assert search() == {"Built-in", "星海"}
        assert requests.count("api.bgm.tv") == 1
        assert client.post(f"{prefix}/{pid}/disable").status_code == 200
        assert search() == {"Built-in"}
        assert client.delete(f"{prefix}/{pid}").status_code == 200
        assert search() == {"Built-in"}
        assert requests.count("api.bgm.tv") == 1


def test_voice_plugin_consumes_raw_and_chunked_tts_with_fallback(tmp_path, monkeypatch):
    observed = []

    async def sapi(text, voice):
        observed.append((text, voice))
        if text.startswith("fail"):
            raise RuntimeError("private error")
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x00\x00" * 20)
        return output.getvalue(), "wav"

    monkeypatch.setattr("app.voice.providers._synthesize_windows_sapi", sapi)
    with TestClient(create_app(Settings(data_dir=tmp_path), tts_override=DefaultVoice())) as client:
        prefix = "/api/v1/plugins"
        pid = "windows-sapi-voice"
        voice = f"plugin:{pid}:sapi:zh-CN-YunxiNeural"

        def raw(text="测试", selected=voice):
            r = client.post("/api/v1/voice/tts?raw=true", json={"text": text, "voice": selected})
            assert r.status_code == 200
            return r.content

        assert raw() == b"default-audio"
        assert client.post(f"{prefix}/install", json={"catalog_id": pid}).status_code == 200
        assert raw().startswith(b"RIFF")
        assert observed == [("测试", "zh-CN-YunxiNeural")]
        chunks = client.post("/api/v1/voice/tts", json={"text": "一句。二句。", "voice": voice}).json()["chunks"]
        assert [chunk["text"] for chunk in chunks] == ["一句。", "二句。"]
        assert all(base64.b64decode(chunk["audio_base64"]).startswith(b"RIFF") for chunk in chunks)
        assert raw("fail") == b"default-audio"
        assert raw(selected="zh-CN-XiaoxiaoNeural") == b"default-audio"
        assert client.post(f"{prefix}/{pid}/disable").status_code == 200
        assert raw() == b"default-audio"
        assert client.delete(f"{prefix}/{pid}").status_code == 200
        assert raw() == b"default-audio"


def test_community_upgrade_rejects_incompatible_or_broken_code_and_keeps_old_release(tmp_path):
    from app.db.database import Database
    from app.plugins.manager import PluginManager

    database = Database(tmp_path / "plugins.db")
    database.initialize()
    manager = PluginManager(database, tmp_path)
    source = tmp_path / "community"
    source.mkdir()
    assert "community-fixture" not in {item["id"] for item in manager.list_catalog()}

    def publish(version, source_code, api_version="1"):
        manifest = {
            "id": "community-fixture", "name": "Community", "version": version,
            "api_version": api_version, "tools": [{"name": "say", "handler": "say"}],
        }
        (source / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (source / "plugin.py").write_text(source_code, encoding="utf-8")

    publish("1.0.0", "def say(arguments, ctx): return 'v1'")
    installed = manager.install_from_dir(source)
    qualified = "plugin__community-fixture__say"
    assert asyncio.run(manager.execute_tool(qualified, {})).text == "v1"

    publish("2.0.0", "def say(arguments, ctx): return 'v2'")
    updated = manager.update_from_dir(installed.id, source)
    assert updated.version == "2.0.0"
    assert asyncio.run(manager.execute_tool(qualified, {})).text == "v2"

    publish("3.0.0", "def say(arguments, ctx): return 'partial'\nraise RuntimeError()")
    with pytest.raises(ValueError, match="加载失败"):
        manager.update_from_dir(installed.id, source)
    publish("4.0.0", "def say(arguments, ctx): return 'wrong api'", api_version="2")
    with pytest.raises(ValueError, match="Unsupported plugin api_version"):
        manager.update_from_dir(installed.id, source)

    unchanged = manager.list_installed()[0]
    assert unchanged.version == "2.0.0"
    assert asyncio.run(manager.execute_tool(qualified, {})).text == "v2"
    assert "v2" in (Path(unchanged.install_dir) / "plugin.py").read_text(encoding="utf-8")
