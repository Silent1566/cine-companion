import base64
import io
import stat
import zipfile
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.avatar import assets as avatar_assets
from app.avatar.assets import AvatarAssetStore
from app.avatar.director import AvatarDirector, extract_leading_tag
from app.config import Settings
from app.db.database import Database
from app.llm.router import ModelRouter, SlotConfig
from app.main import create_app
from app.voice.base import split_sentences
from app.voice.providers import (
    CustomHttpTTSProvider,
    EdgeTTSProvider,
    OpenAIAudioProvider,
    VoiceService,
)


def _zip_bytes(entries: list[tuple[str, bytes | str, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = mode << 16
            zf.writestr(info, content)
    return buf.getvalue()


def test_sentence_splitter_and_avatar_director() -> None:
    ready, tail = split_sentences("这反转太绝了！你猜到凶手了吗？其实我")
    assert ready == ["这反转太绝了！", "你猜到凶手了吗？"]
    assert tail == "其实我"
    clean, cmd = AvatarDirector.parse_reply("[emotion:surprised|gesture:lean_in] 卧槽真是他！")
    assert clean == "卧槽真是他！"
    assert cmd.emotion == "surprised"
    assert cmd.gesture == "lean_in"


def test_avatar_zip_rejects_path_traversal(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = AvatarAssetStore(db, tmp_path / "avatars")
    raw = _zip_bytes([("../evil.txt", "nope", None)])
    with pytest.raises(ValueError, match="unsafe path"):
        store.import_live2d_zip("bad-pack", raw)


def test_sentence_splitter_edges() -> None:
    assert split_sentences("A?!B...C\nD") == (["A?!", "B...", "C"], "D")
    assert split_sentences("unfinished") == ([], "unfinished")
    assert split_sentences("") == ([], "")


def test_avatar_director_directive_filtering_and_streaming() -> None:
    clean, cmd = AvatarDirector.parse_reply("[emotion:surprised|gesture:lean_in|intensity:9] hi")
    assert (clean, cmd.emotion, cmd.gesture, cmd.intensity) == ("hi", "surprised", "lean_in", 1.0)
    _, cmd = AvatarDirector.parse_reply("[emotion:unknown|intensity:nan] hi")
    assert cmd.emotion == "neutral" and cmd.intensity == 0.5
    bracketed = "[第一集] 节奏不错"
    clean_b, cmd_b = AvatarDirector.parse_reply(bracketed)
    assert clean_b == bracketed and cmd_b.emotion == "neutral"
    assert extract_leading_tag("[emotion:sur") == (True, None, "")
    found, streamed_cmd, rest = extract_leading_tag("[emotion:happy|speaking:true] hey")
    assert found and streamed_cmd is not None and streamed_cmd.emotion == "happy"
    assert streamed_cmd.speaking is True and rest == "hey"


@pytest.mark.asyncio
async def test_edge_tts_provider_with_fake_communicator() -> None:
    class FakeCommunicate:
        def __init__(self, text: str, voice: str) -> None:
            self.text = text
            self.voice = voice

        async def stream(self):
            yield {"type": "WordBoundary", "text": self.text}
            yield {"type": "audio", "data": b"part1"}
            yield {"type": "audio", "data": b"part2"}

    audio, fmt = await EdgeTTSProvider(FakeCommunicate).synthesize("你好", "zh-CN-XiaoxiaoNeural")
    assert (audio, fmt) == (b"part1part2", "mp3")


@pytest.mark.asyncio
async def test_openai_and_custom_http_audio_providers_respect_client_ownership() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"openai-mp3")
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "转写成功"})
        if req.url.path.endswith("/custom-raw"):
            return httpx.Response(200, content=b"raw-wav", headers={"x-audio-format": "wav"})
        return httpx.Response(
            200,
            json={"audio_base64": base64.b64encode(b"b64-mp3").decode("ascii"), "format": "mp3"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        oa = OpenAIAudioProvider("https://example.test/v1", api_key="k", http_client=client)
        assert await oa.synthesize("hi", "alloy") == (b"openai-mp3", "mp3")
        assert await oa.transcribe(b"webm") == "转写成功"
        raw_tts = CustomHttpTTSProvider("https://example.test/custom-raw", http_client=client)
        assert await raw_tts.synthesize("hi", "v") == (b"raw-wav", "wav")
        json_tts = CustomHttpTTSProvider("https://example.test/custom-json", http_client=client)
        assert await json_tts.synthesize("hi", "v") == (b"b64-mp3", "mp3")
        assert not client.is_closed


@pytest.mark.asyncio
async def test_voice_service_routes_slots_and_reports_unconfigured_stt(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    router = ModelRouter(db, Settings(data_dir=tmp_path))
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"oa-audio")
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "heard"})
        return httpx.Response(200, content=b"custom-audio", headers={"x-audio-format": "wav"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = VoiceService(router, http_client=client)
        with pytest.raises(RuntimeError, match="STT provider not configured"):
            await service.transcribe(b"audio")
        router.upsert_slot(SlotConfig("tts", "edge_tts"))
        assert isinstance(service._make_tts(), EdgeTTSProvider)
        router.upsert_slot(SlotConfig("tts", "openai_tts", base_url="https://tts.test/v1", model="tts-1"))
        assert await service.synthesize("hello", "alloy") == (b"oa-audio", "mp3")
        router.upsert_slot(SlotConfig("tts", "cosyvoice", base_url="https://cosy.test/tts"))
        assert await service.synthesize("hello", "v1") == (b"custom-audio", "wav")
        router.upsert_slot(SlotConfig("stt", "openai_whisper", base_url="https://stt.test/v1"))
        assert await service.transcribe(b"bytes") == "heard"
    assert any("/audio/speech" in u for u in seen) and any("/audio/transcriptions" in u for u in seen)


def test_live2d_zip_hardening_and_vrm_persona_reassignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = AvatarAssetStore(db, tmp_path / "avatars")

    for hostile in (
        _zip_bytes([("/etc/passwd", "x", None)]),
        _zip_bytes([("C:/evil.txt", "x", None)]),
        _zip_bytes([("link.model3.json", "target", stat.S_IFLNK | 0o777)]),
    ):
        with pytest.raises(ValueError, match="unsafe path"):
            store.import_live2d_zip("hostile", hostile)

    with pytest.raises(ValueError, match="missing .model3.json"):
        store.import_live2d_zip("no-model", _zip_bytes([("tex.png", b"PNG", None)]))

    with pytest.raises(ValueError, match="invalid zip"):
        store.import_live2d_zip("corrupt", b"not-a-zip")

    good_zip = _zip_bytes([("sub/hero.model3.json", '{"Version": 3}', None), ("sub/tex.png", b"PNG", None)])
    live2d = store.import_live2d_zip("Hero", good_zip)
    assert live2d["format"] == "live2d" and live2d["entry_path"].endswith("/sub/hero.model3.json")
    assert store.resolve_asset_file(live2d["id"], "sub/tex.png").read_bytes() == b"PNG"
    with pytest.raises(ValueError, match="unsafe path"):
        store.resolve_asset_file(live2d["id"], "/etc/passwd")

    # Verify actual streamed-byte cap catches oversized decompression.
    monkeypatch.setattr(avatar_assets, "_MAX_ZIP_BYTES", 16)
    oversized = _zip_bytes([("m.model3.json", "{}", None), ("big.bin", b"A" * 64, None)])
    with pytest.raises(ValueError, match="zip limits exceeded"):
        store.import_live2d_zip("bomb", oversized)

    # Deleting an asset assigned to a persona reassigns the persona back to builtin-default-3d.
    vrm = store.import_vrm("CustomVRM", b"glTFpayload")
    with closing(db.connect()) as conn, conn:
        conn.execute(
            "UPDATE personas SET avatar_asset_id = ? WHERE id = 'persona-default'",
            (vrm["id"],),
        )
    assert store.delete_asset(vrm["id"]) is True
    with closing(db.connect()) as conn:
        assigned = conn.execute("SELECT avatar_asset_id FROM personas WHERE id = 'persona-default'").fetchone()[0]
    assert assigned == "builtin-default-3d"
    assert not (tmp_path / "avatars" / vrm["id"]).exists()
    with pytest.raises(ValueError, match="builtin"):
        store.delete_asset("builtin-default-3d")


def test_rest_voice_and_avatar_endpoints_and_file_auth(tmp_path: Path) -> None:
    class FakeTTS:
        async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
            return f"{voice}:{text}".encode("utf-8"), "mp3"

    class FakeSTT:
        async def transcribe(self, audio_bytes: bytes, filename: str = "a.webm", content_type: str = "audio/webm") -> str:
            return f"len={len(audio_bytes)}"

    app = create_app(Settings(data_dir=tmp_path, api_token="sec"))
    app.state.voice_service.tts_override = FakeTTS()
    app.state.voice_service.stt_override = FakeSTT()
    client = TestClient(app)
    auth = {"Authorization": "Bearer sec"}

    assert client.post("/api/v1/voice/tts", json={"text": "hi"}).status_code == 401
    tts_json = client.post("/api/v1/voice/tts", json={"text": "你好！今晚看什么？片单", "voice": "v1"}, headers=auth)
    assert tts_json.status_code == 200
    body = tts_json.json()
    assert [(c["seq"], c["text"]) for c in body["chunks"]] == [(0, "你好！"), (1, "今晚看什么？"), (2, "片单")]
    assert base64.b64decode(body["chunks"][0]["audio_base64"]) == "v1:你好！".encode("utf-8")
    assert body["audio_base64"] is None
    assert all(base64.b64decode(chunk["audio_base64"]) for chunk in body["chunks"])
    single = client.post("/api/v1/voice/tts", json={"text": "你好", "voice": "v1"}, headers=auth).json()
    assert len(single["chunks"]) == 1
    assert single["audio_base64"] == single["chunks"][0]["audio_base64"]
    tts_raw = client.post("/api/v1/voice/tts?raw=true", json={"text": "你好", "voice": "v1"}, headers=auth)
    assert tts_raw.status_code == 200 and tts_raw.headers["content-type"].startswith("audio/mpeg")

    stt_res = client.post("/api/v1/voice/transcribe", files={"file": ("a.webm", b"1234", "audio/webm")}, headers=auth)
    assert stt_res.status_code == 200 and stt_res.json() == {"text": "len=4"}

    # Unconfigured STT maps cleanly to 503.
    app.state.voice_service.stt_override = None
    stt_503 = client.post("/api/v1/voice/transcribe", files={"file": ("a.webm", b"1234", "audio/webm")}, headers=auth)
    assert stt_503.status_code == 503

    # Avatar upload, patch (name + expression_map), file auth (header + query token), delete.
    upload = client.post(
        "/api/v1/avatars",
        data={"name": "MyVRM"},
        files={"file": ("hero.vrm", b"glTF1234", "application/octet-stream")},
        headers=auth,
    )
    assert upload.status_code == 201
    aid = upload.json()["id"]
    patched = client.patch(
        f"/api/v1/avatars/{aid}",
        json={"name": "RenamedVRM", "expression_map": {"happy": "Joy"}},
        headers=auth,
    )
    assert patched.status_code == 200 and patched.json()["name"] == "RenamedVRM"
    assert patched.json()["expression_map"] == {"happy": "Joy"}

    file_url = f"/api/v1/avatars/{aid}/files/model.vrm"
    assert client.get(file_url).status_code == 401
    assert client.get(file_url, headers=auth).content == b"glTF1234"
    assert client.get(f"{file_url}?token=sec").content == b"glTF1234"
    assert client.delete("/api/v1/avatars/builtin-default-3d", headers=auth).status_code == 400
    assert client.delete(f"/api/v1/avatars/{aid}", headers=auth).status_code == 200


@pytest.mark.asyncio
async def test_edge_tts_provider_falls_back_to_backup_voice_on_1006_error() -> None:
    seen_voices: list[str] = []

    class _FlakyComm:
        def __init__(self, text: str, voice: str) -> None:
            self.voice = voice
            seen_voices.append(voice)

        async def stream(self):
            if self.voice == "zh-CN-XiaoxiaoNeural":
                raise RuntimeError("close code 1006, received: turn.start")
            yield {"type": "audio", "data": b"backup-mp3"}

    provider = EdgeTTSProvider(communicator_factory=_FlakyComm, enable_local_fallback=False)
    audio, fmt = await provider.synthesize("你好", "zh-CN-XiaoxiaoNeural")
    assert audio == b"backup-mp3" and fmt == "mp3"
    assert seen_voices == ["zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural"]
