import io
import zipfile
from pathlib import Path

import pytest

from app.avatar.assets import AvatarAssetStore
from app.avatar.director import AvatarDirector
from app.db.database import Database
from app.voice.base import split_sentences
from app.avatar.director import extract_leading_tag
from app.voice.providers import EdgeTTSProvider, OpenAIAudioProvider, CustomHttpTTSProvider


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
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    with pytest.raises(ValueError, match="unsafe path"):
        store.import_live2d_zip("bad-pack", buf.getvalue())

def test_sentence_splitter_edges() -> None:
    assert split_sentences("A?!B...C\nD") == (["A?!", "B...", "C"], "D")
    assert split_sentences("unfinished") == ([], "unfinished")
    assert split_sentences("") == ([], "")

def test_avatar_tags_and_streaming_helper() -> None:
    clean, cmd = AvatarDirector.parse_reply("[emotion:surprised|gesture:lean_in|intensity:9] hi")
    assert (clean, cmd.emotion, cmd.gesture, cmd.intensity) == ("hi", "surprised", "lean_in", 1)
    _, cmd = AvatarDirector.parse_reply("[emotion:unknown|intensity:-2] hi")
    assert cmd.emotion == "neutral" and cmd.intensity == 0
    original = " plain? text "
    assert AvatarDirector.parse_reply(original)[0] == original
    assert extract_leading_tag("[emotion:sur") == (True, None, "")
    found, cmd, rest = extract_leading_tag("[emotion:happy] hey")
    assert found and cmd.emotion == "happy" and rest == "hey"

def test_edge_tts_fake_communicator() -> None:
    import asyncio
    class Fake:
        def __init__(self, text, voice): pass
        async def stream(self): yield {"type":"audio","data":b"audio"}
    assert asyncio.run(EdgeTTSProvider(Fake).synthesize("x", "v")) == (b"audio", "mp3")

def test_openai_audio_mock_transport_ownership() -> None:
    import asyncio, httpx
    async def run():
        async def handler(req): return httpx.Response(200,content=b"mp3") if req.url.path.endswith("speech") else httpx.Response(200,json={"text":"ok"})
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)); p=OpenAIAudioProvider("https://example.test/v1",http_client=client)
        assert await p.synthesize("x","v")== (b"mp3","mp3")
        assert await p.transcribe(b"audio")=="ok"
        assert not client.is_closed
        await client.aclose()
    asyncio.run(run())

def test_custom_http_raw_and_base64_audio() -> None:
    import asyncio,base64,httpx
    async def run():
        responses=[httpx.Response(200,content=b"raw",headers={"x-audio-format":"wav"}),httpx.Response(200,json={"audio_base64":base64.b64encode(b"decoded").decode(),"format":"mp3"})]
        async def handler(req): return responses.pop(0)
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)); p=CustomHttpTTSProvider("https://example.test",http_client=client)
        assert await p.synthesize("x","v")== (b"raw","wav")
        assert await p.synthesize("x","v")== (b"decoded","mp3")
        await client.aclose()
    asyncio.run(run())

def test_vrm_validation_map_and_delete(tmp_path: Path) -> None:
    db=Database(tmp_path/"cine.db"); db.initialize(); store=AvatarAssetStore(db,tmp_path/"assets")
    asset=store.import_vrm("ok",b"glTFpayload")
    with pytest.raises(ValueError): store.import_vrm("bad",b"no")
    with pytest.raises(ValueError): store.import_vrm("empty",b"")
    with pytest.raises(ValueError): store.delete_asset("builtin-default-3d")
    with pytest.raises(ValueError,match="unsafe path"): store.resolve_asset_file(asset["id"],"../outside")
    store.update_expression_map(asset["id"],{"happy":"Joy"})
    assert store.get_asset(asset["id"])["expression_map"]=={"happy":"Joy"}
    assert store.delete_asset(asset["id"])