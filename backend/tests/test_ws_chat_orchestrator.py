import asyncio
import base64
import json
from collections.abc import AsyncIterator
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from anyio import CancelScope
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.types import Receive, Scope, Send
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.main import create_app


class FakeStreamLLM:
    async def stream(self, slot: str, messages: list[dict]):
        yield "[emotion:happy|gesture:nod] "
        yield "晚上好！"
        yield "今晚想看悬疑片吗？"

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        return '{"memories": [], "taste_traits": [], "supersede_ids": []}'

    async def embed(self, text: str) -> list[float] | None:
        return None


class FakeTTS:
    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        return (b"FAKE_MP3_" + text.encode("utf-8"), "mp3")


def test_ws_chat_streams_text_avatar_and_tts_chunks(tmp_path: Path) -> None:
    app = create_app(
        Settings(data_dir=tmp_path, api_token="tok"),
        llm_override=FakeStreamLLM(),
        tts_override=FakeTTS(),
    )
    client = TestClient(app)
    with client.websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        ws.send_json({
            "type": "chat.send", "id": "m1", "ts": 1,
            "payload": {"text": "你好", "request_tts": True},
        })
        events = []
        while True:
            msg = ws.receive_json()
            events.append(msg)
            if msg["type"] == "chat.done":
                break
    types = [e["type"] for e in events]
    assert "avatar.command" in types
    assert "voice.chunk" in types
    done = next(e for e in events if e["type"] == "chat.done")
    assert "晚上好！今晚想看悬疑片吗？" == done["payload"]["full_text"]
    assert done["payload"]["emotion"] == "happy"


def _send(
    ws: WebSocketTestSession, event: str, event_id: str, **payload: Any,
) -> None:
    ws.send_json({"type": event, "id": event_id, "ts": 1, "payload": payload})


def _receive_through(
    ws: WebSocketTestSession, event: str, *, allow_tts_error: bool = False,
) -> list[dict]:
    frames = []
    for _ in range(30):
        envelope = ws.receive_json()
        assert set(envelope) == {"type", "id", "ts", "payload"}
        assert isinstance(envelope["id"], str)
        assert isinstance(envelope["ts"], (int, float))
        frames.append(envelope)
        if envelope["type"] == event:
            return frames
        if envelope["type"] == "error":
            assert allow_tts_error and envelope["payload"]["code"] == "tts_error", envelope
    pytest.fail(f"No {event!r} frame in the first 30 messages")


class SplitTagLLM(FakeStreamLLM):
    async def stream(
        self, slot: str, messages: list[dict],
    ) -> AsyncIterator[str]:
        for part in (
            "  [emo", "tion:amused|ges", "ture:nod]", "  哈哈", "！ ", "还有尾句",
        ):
            yield part


def test_split_avatar_tag_is_not_streamed_or_synthesized(tmp_path: Path) -> None:
    app = create_app(
        Settings(data_dir=tmp_path, api_token="tok"), SplitTagLLM(), FakeTTS(),
    )
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        _send(ws, "chat.send", "split", text="你好", request_tts=True)
        events = _receive_through(ws, "chat.done")

    avatars = [e["payload"] for e in events if e["type"] == "avatar.command"]
    assert [(a["emotion"], a["gesture"], a["speaking"]) for a in avatars] == [
        ("amused", "nod", True), ("amused", "nod", False),
    ]
    assert [e["payload"]["delta"] for e in events if e["type"] == "chat.delta"] == [
        "哈哈", "！ ", "还有尾句",
    ]
    audio = [e["payload"] for e in events if e["type"] == "voice.chunk"]
    assert [(a["seq"], a["text"], a["format"]) for a in audio] == [
        (0, "哈哈！", "mp3"), (1, "还有尾句", "mp3"),
    ]
    assert all(e["payload"]["turn_id"] == "split" for e in events)
    assert events[-1]["payload"] == {
        "turn_id": "split", "full_text": "哈哈！ 还有尾句",
        "emotion": "amused", "interrupted": False,
    }
    assert base64.b64decode(audio[0]["audio_base64"]) == (
        b"FAKE_MP3_" + "哈哈！".encode()
    )


async def test_extended_split_directive_never_leaks_into_text(tmp_path: Path) -> None:
    class VerboseTagLLM(FakeStreamLLM):
        async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
            yield "[emotion:thinking|gesture:"
            yield "x" * 170
            yield "] 你好。"

    app = create_app(Settings(data_dir=tmp_path), VerboseTagLLM())
    result = await app.state.chat_orchestrator.handle_chat_turn(
        "persona-default", "session", "你好",
    )
    assert result["full_text"] == "你好。"
    assert result["emotion"] == "thinking"


async def test_tag_only_completion_persists_final_avatar_emotion(
    tmp_path: Path,
) -> None:
    class TagOnlyLLM(FakeStreamLLM):
        async def stream(
            self, slot: str, messages: list[dict],
        ) -> AsyncIterator[str]:
            yield "[emotion:happy|gesture:nod]"

    app = create_app(Settings(data_dir=tmp_path), TagOnlyLLM())
    done = await app.state.chat_orchestrator.handle_chat_turn(
        "persona-default", "session", "你好",
    )
    assert done["full_text"] == "" and done["interrupted"] is False
    history = app.state.memory_store.list_messages("persona-default", "session")
    assert [(m["role"], m["content"], m["emotion"]) for m in history] == [
        ("user", "你好", None), ("assistant", "", "happy"),
    ]


@pytest.mark.parametrize(("path", "code"), [
    ("persona-default?token=wrong", 4401),
    ("persona-default", 4401),
    ("missing?token=tok", 4404),
])
def test_ws_rejects_invalid_handshakes(tmp_path: Path, path: str, code: int) -> None:
    client = TestClient(create_app(Settings(data_dir=tmp_path, api_token="tok")))
    with pytest.raises(WebSocketDisconnect) as failure:
        with client.websocket_connect(f"/ws/v1/session/{path}"):
            pytest.fail("The server accepted a rejected WebSocket handshake")
    assert failure.value.code == code


def test_ws_requires_bearer_header_but_accepts_raw_query_token(
    tmp_path: Path,
) -> None:
    client = TestClient(create_app(Settings(data_dir=tmp_path, api_token="tok")))
    path = "/ws/v1/session/persona-default"
    with pytest.raises(WebSocketDisconnect) as failure:
        with client.websocket_connect(path, headers={"Authorization": "tok"}):
            pytest.fail("The server accepted a bare Authorization token")
    assert failure.value.code == 4401

    with client.websocket_connect(path + "?token=tok"):
        pass
    with client.websocket_connect(path, headers={"Authorization": "Bearer tok"}):
        pass
    with client.websocket_connect(
        path + "?token=wrong", headers={"Authorization": "Bearer tok"},
    ):
        pass


def test_invalid_frames_do_not_drop_connection(tmp_path: Path) -> None:
    client = TestClient(create_app(Settings(data_dir=tmp_path, api_token="tok"), FakeStreamLLM()))
    with client.websocket_connect(
        "/ws/v1/session/persona-default", headers={"Authorization": "Bearer tok"},
    ) as ws:
        ws.send_text("{not-json}")
        _receive_through(ws, "error")
        ws.send_bytes(b"not a text frame")
        _receive_through(ws, "error")
        ws.send_json({"type": "chat.send", "id": "no-ts", "payload": {"text": "你好"}})
        _receive_through(ws, "error")
        for kind, payload in [
            ("chat.send", {}),
            ("chat.send", {"text": "  "}),
            ("chat.send", {"text": "你好", "request_tts": "false"}),
            ("audio.interrupt", {}),
            ("unknown", {}),
        ]:
            _send(ws, kind, "invalid", **payload)
            error = _receive_through(ws, "error")[-1]["payload"]
            if kind == "chat.send":
                assert error.keys() == {"code", "message", "retryable", "turn_id"}
                assert error["turn_id"] == "invalid"
            else:
                assert error.keys() == {"code", "message", "retryable"}
            assert error["retryable"] is False
        _send(ws, "chat.send", "valid", text="你好")
        assert _receive_through(ws, "chat.done")[-1]["payload"]["turn_id"] == "valid"


class FlakyStreamLLM(FakeStreamLLM):
    async def stream(
        self, slot: str, messages: list[dict],
    ) -> AsyncIterator[str]:
        if messages[-1]["content"] == "失败":
            yield "部分回复。"
            raise RuntimeError("private provider details")
        yield "下一轮。"


def test_chat_provider_error_ends_speaking_and_allows_next_turn(tmp_path: Path) -> None:
    client = TestClient(create_app(Settings(data_dir=tmp_path, api_token="tok"), FlakyStreamLLM()))
    with client.websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        _send(ws, "chat.send", "fail", text="失败")
        events = _receive_through(ws, "error")
        assert events[-2]["type"] == "avatar.command"
        assert events[-2]["payload"]["speaking"] is False
        error = events[-1]["payload"]
        assert error["retryable"] is True
        assert "private provider details" not in error["message"]
        _send(ws, "chat.send", "next", text="再来")
        assert _receive_through(ws, "chat.done")[-1]["payload"]["full_text"] == "下一轮。"


def test_unsupported_tts_format_emits_error_not_voice_chunk(tmp_path: Path) -> None:
    class OggTTS(FakeTTS):
        async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
            return b"fake-ogg", "ogg"

    app = create_app(Settings(data_dir=tmp_path), FakeStreamLLM(), OggTTS())
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default") as ws:
        _send(ws, "chat.send", "ogg", text="你好", request_tts=True)
        events = _receive_through(ws, "chat.done", allow_tts_error=True)
        assert [e["payload"]["code"] for e in events if e["type"] == "error"] == [
            "tts_error",
        ]
        assert not any(e["type"] == "voice.chunk" for e in events)
        _send(ws, "chat.send", "text", text="只发文字")
        assert _receive_through(ws, "chat.done")[-1]["payload"]["turn_id"] == "text"


def test_tts_failure_does_not_truncate_or_discard_chat(tmp_path: Path) -> None:
    class FailingTTS(FakeTTS):
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
            self.calls.append(text)
            raise RuntimeError("TTS provider is unavailable")

    tts = FailingTTS()
    app = create_app(Settings(data_dir=tmp_path, api_token=""), FakeStreamLLM(), tts)
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default") as ws:
        _send(ws, "chat.send", "fallback", text="你好", request_tts=True)
        events = _receive_through(ws, "chat.done", allow_tts_error=True)

    errors = [e["payload"] for e in events if e["type"] == "error"]
    assert errors == [{
        "code": "tts_error", "message": "TTS provider is unavailable", "retryable": True,
    }]
    deltas = [e["payload"]["delta"] for e in events if e["type"] == "chat.delta"]
    assert deltas == ["晚上好！", "今晚想看悬疑片吗？"]
    assert tts.calls == ["晚上好！"]
    assert events[-2]["type"] == "avatar.command"
    assert events[-2]["payload"]["speaking"] is False
    assert events[-1]["payload"] == {
        "turn_id": "fallback", "full_text": "晚上好！今晚想看悬疑片吗？",
        "emotion": "happy", "interrupted": False,
    }
    history = app.state.memory_store.list_messages("persona-default")
    assert history[-1]["role"] == "assistant"
    assert history[-1]["content"] == "晚上好！今晚想看悬疑片吗？"


class BlockingLLM(FakeStreamLLM):
    def __init__(self, phase: str, blocked: Event) -> None:
        self.phase = phase
        self.blocked = blocked
        self.closed = Event()
        self.next_history: list[dict] = []

    async def stream(
        self, slot: str, messages: list[dict],
    ) -> AsyncIterator[str]:
        if messages[-1]["content"] != "开始":
            self.next_history = messages[1:-1]
            yield "新的回复。"
            return
        # Provider streams may hold a task-bound async context across yields.
        with CancelScope():
            try:
                yield "[emotion:thinking] 第一句。"
                if self.phase == "llm":
                    self.blocked.set()
                    await asyncio.sleep(1.5)
                yield "第二句。第三句。"
            finally:
                self.closed.set()


class BlockingTTS(FakeTTS):
    def __init__(self, phase: str, blocked: Event) -> None:
        self.phase = phase
        self.blocked = blocked
        self.calls: list[str] = []
        self.cancelled = Event()

    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        self.calls.append(text)
        if text == "第二句。" and self.phase == "tts":
            self.blocked.set()
            try:
                await asyncio.sleep(1.5)
            except asyncio.CancelledError:
                self.cancelled.set()
                raise
        return await super().synthesize(text, voice)


@pytest.mark.parametrize(("phase", "partial", "started_sentences"), [
    ("llm", "第一句。", ["第一句。"]),
    ("tts", "第一句。第二句。第三句。", ["第一句。", "第二句。"]),
])
def test_interrupt_cancels_in_flight_provider_and_keeps_partial_history(
    tmp_path: Path, phase: str, partial: str, started_sentences: list[str],
) -> None:
    blocked = Event()
    llm = BlockingLLM(phase, blocked)
    tts = BlockingTTS(phase, blocked)
    settings = Settings(data_dir=tmp_path, api_token="tok")
    with TestClient(create_app(settings, llm, tts)).websocket_connect(
        "/ws/v1/session/persona-default?token=tok",
    ) as ws:
        _send(ws, "chat.send", "old", text="开始", request_tts=True)
        audio = _receive_through(ws, "voice.chunk")[-1]["payload"]
        assert audio["text"] == "第一句。"
        assert blocked.wait(timeout=3), f"{phase} provider never blocked"
        _send(ws, "audio.interrupt", "stale", turn_id="some-other-turn")
        _send(ws, "audio.interrupt", "stop", turn_id="old")
        events = _receive_through(ws, "chat.done")
        assert not any(e["type"] == "voice.chunk" for e in events)
        assert events[-2]["type"] == "avatar.command"
        assert events[-2]["payload"]["speaking"] is False
        assert events[-1]["payload"] == {
            "turn_id": "old", "full_text": partial,
            "emotion": "thinking", "interrupted": True,
        }
        assert llm.closed.is_set()
        assert phase != "tts" or tts.cancelled.is_set()
        assert tts.calls == started_sentences

        _send(ws, "chat.send", "new", text="重新来", request_tts=True)
        done = _receive_through(ws, "chat.done")[-1]["payload"]
        assert done["turn_id"] == "new" and not done["interrupted"]
        assert done["full_text"] == "新的回复。"
        assert llm.next_history == [
            {"role": "user", "content": "开始"},
            {"role": "assistant", "content": partial},
        ]


def test_new_chat_replaces_in_flight_turn(tmp_path: Path) -> None:
    blocked = Event()
    llm = BlockingLLM("llm", blocked)
    settings = Settings(data_dir=tmp_path, api_token="tok")
    with TestClient(create_app(settings, llm)).websocket_connect(
        "/ws/v1/session/persona-default?token=tok",
    ) as ws:
        _send(ws, "chat.send", "old", text="开始")
        _receive_through(ws, "chat.delta")
        assert blocked.wait(timeout=3)
        _send(ws, "chat.send", "new", text="重新来")
        assert _receive_through(ws, "chat.done")[-1]["payload"]["interrupted"] is True
        assert _receive_through(ws, "chat.done")[-1]["payload"]["turn_id"] == "new"
        assert llm.closed.is_set()


def test_disconnect_closes_in_flight_stream_without_waiting_for_next_delta(
    tmp_path: Path,
) -> None:
    blocked = Event()
    llm = BlockingLLM("llm", blocked)
    settings = Settings(data_dir=tmp_path, api_token="tok")
    app = create_app(settings, llm)
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        _send(ws, "chat.send", "old", text="开始")
        _receive_through(ws, "chat.delta")
        assert blocked.wait(timeout=3)
    assert llm.closed.is_set()
    assert [(m["role"], m["content"], m["emotion"]) for m in
            app.state.memory_store.list_messages("persona-default")] == [
        ("user", "开始", None),
        ("assistant", "第一句。", "thinking"),
    ]


async def test_disconnect_is_received_during_replacement_cleanup(
    tmp_path: Path,
) -> None:
    closing_stream = asyncio.Event()
    release_stream = asyncio.Event()
    closed_stream = asyncio.Event()
    received_disconnect = asyncio.Event()
    replacements: list[str] = []

    class SlowClosingLLM(FakeStreamLLM):
        async def stream(
            self, slot: str, messages: list[dict],
        ) -> AsyncIterator[str]:
            if messages[-1]["content"] != "开始":
                replacements.append(messages[-1]["content"])
                yield "新的回复。"
                return
            try:
                yield "部分回复。"
                await asyncio.Future()
            finally:
                closing_stream.set()
                await release_stream.wait()
                closed_stream.set()

    app = create_app(Settings(data_dir=tmp_path, api_token=""), SlowClosingLLM())
    inbound: asyncio.Queue[dict] = asyncio.Queue()
    outbound: asyncio.Queue[dict] = asyncio.Queue()
    scope = {
        "type": "websocket",
        "path": "/ws/v1/session/persona-default",
        "headers": [],
        "query_string": b"",
        "subprotocols": [],
    }

    async def receive() -> dict:
        frame = await inbound.get()
        if frame["type"] == "websocket.disconnect":
            received_disconnect.set()
        return frame

    def send_chat(turn_id: str, text: str) -> None:
        inbound.put_nowait({
            "type": "websocket.receive",
            "text": json.dumps({
                "type": "chat.send", "id": turn_id, "ts": 1,
                "payload": {"text": text},
            }),
        })

    inbound.put_nowait({"type": "websocket.connect"})
    task = asyncio.create_task(app(scope, receive, outbound.put))
    disconnect = {"type": "websocket.disconnect", "code": 1000}
    try:
        assert (await asyncio.wait_for(outbound.get(), 3))["type"] == "websocket.accept"
        send_chat("original", "开始")
        for stage in ("thinking", "streaming"):
            frame = await asyncio.wait_for(outbound.get(), 3)
            event = json.loads(frame["text"])
            assert event["type"] == "chat.status"
            assert event["payload"]["stage"] == stage
            assert event["payload"]["turn_id"] == "original"
        for kind in ("avatar.command", "chat.delta"):
            frame = await asyncio.wait_for(outbound.get(), 3)
            assert json.loads(frame["text"])["type"] == kind
        send_chat("replacement", "换个话题")
        await asyncio.wait_for(closing_stream.wait(), 3)
        send_chat("last", "再换一个")
        inbound.put_nowait(disconnect)
        await asyncio.wait_for(received_disconnect.wait(), 1)
        assert not closed_stream.is_set()
        assert replacements == []
    finally:
        release_stream.set()
        if not received_disconnect.is_set():
            inbound.put_nowait(disconnect)
        await asyncio.wait_for(task, 5)

    assert closed_stream.is_set()
    assert replacements == []
    assert outbound.empty()
    history = app.state.memory_store.list_messages("persona-default")
    assert [row["content"] for row in history] == ["开始", "部分回复。"]


class PromptLLM(FakeStreamLLM):
    def __init__(self, failed_embedding: bool = False) -> None:
        self.failed_embedding = failed_embedding
        self.messages: list[dict] = []

    async def embed(self, text: str) -> list[float] | None:
        if self.failed_embedding:
            raise RuntimeError("Embedding provider unavailable")
        return [1.0, 0.0]

    async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
        self.messages = messages
        yield "我们从已知线索推理吧。"


def test_progress_chat_uses_persona_bond_and_top_ranked_context(tmp_path: Path) -> None:
    llm = PromptLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    client = TestClient(app)
    persona = client.post(
        "/api/v1/personas",
        headers={"Authorization": "Bearer tok"},
        json={
            "name": "松子",
            "system_persona": "熟悉悬疑类型",
            "speaking_style": "先分析再吐槽",
        },
    )
    assert persona.status_code in (200, 201)
    persona_id = persona.json()["id"]
    store = app.state.memory_store
    for i in range(14):
        store.add_memory(
            persona_id, "fact", f"普通片单条目{i}", importance=5, embedding=[0.0, -1.0],
        )
    store.add_memory(
        persona_id, "episodic", "记住停电那晚", "不相信戴帽子的角色",
        media_ref_key="tmdb:tv:99", importance=1,
    )
    store.add_memory(
        persona_id, "prediction", "狸猫猜想", importance=1, embedding=[1.0, 0.0],
    )
    for i in range(10):
        store.upsert_taste_trait(persona_id, "pacing_pref", f"慢节奏偏好{i}", confidence=0.9)
    store.upsert_taste_trait(persona_id, "trope_dislike", "不确定是否讨厌闪回", confidence=0.1)
    assert app.state.bond_engine.record_watch_progress(
        persona_id, completed_delta=3,
    )["bond_stage"] == "watch_buddy"

    with client.websocket_connect(f"/ws/v1/session/{persona_id}?token=tok") as ws:
        _send(
            ws, "chat.send", "progress", text="他是不是反派？",
            episode_progress={"media_ref_key": "tmdb:tv:99", "episode_label": "S01E04 22:10"},
        )
        assert _receive_through(ws, "chat.done")[-1]["payload"]["interrupted"] is False

    system = llm.messages[0]
    assert system["role"] == "system"
    prompt = system["content"]
    for value in (
        "松子", "熟悉悬疑类型", "先分析再吐槽", "watch_buddy", "雷点",
        "记住停电那晚", "不相信戴帽子的角色", "狸猫猜想", "慢节奏偏好9",
        "S01E04 22:10", "严禁提及、暗示或剧透任何超出当前进度的剧情发展",
        "必须站在当前进度与用户一起推理猜测",
    ):
        assert value in prompt
    assert prompt.count("普通片单条目") == 6
    assert prompt.count("慢节奏偏好") == 10
    assert "不确定是否讨厌闪回" not in prompt
    assert llm.messages[-1] == {"role": "user", "content": "他是不是反派？"}


async def test_string_progress_survives_embedding_failure(tmp_path: Path) -> None:
    llm = PromptLLM(failed_embedding=True)
    app = create_app(Settings(data_dir=tmp_path), llm)
    app.state.memory_store.add_memory("persona-default", "fact", "颠倒钟楼的线索")
    result = await app.state.chat_orchestrator.handle_chat_turn(
        "persona-default", "discussion", "钟楼", episode_progress="第二季 第三集",
    )
    assert result["full_text"] == "我们从已知线索推理吧。"
    assert "第二季 第三集" in llm.messages[0]["content"]
    assert "颠倒钟楼的线索" in llm.messages[0]["content"]


class ConsolidatingLLM(FakeStreamLLM):
    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        assert slot == "memory" and json_mode
        return (
            '{"memories": [{"kind": "preference", "summary": "喜欢无声推理"}], '
            '"taste_traits": [], "supersede_ids": []}'
        )


def test_consolidation_emits_update_at_configured_threshold(
    tmp_path: Path,
) -> None:
    app = create_app(Settings(data_dir=tmp_path), ConsolidatingLLM())
    store = app.state.memory_store
    orchestrator = app.state.chat_orchestrator
    orchestrator.consolidation_threshold = 2
    store.append_message("persona-default", "another-session", "user", "无关发言")
    with TestClient(app).websocket_connect(
        "/ws/v1/session/persona-default",
    ) as ws:
        _send(ws, "chat.send", "first", text="先聊一句")
        _receive_through(ws, "chat.done")
        _send(ws, "chat.send", "learn", text="喜欢无声推理")
        events = _receive_through(ws, "memory.updated")
    assert [e["type"] for e in events[-2:]] == ["chat.done", "memory.updated"]
    assert events[-2]["payload"]["interrupted"] is False
    assert events[-1]["payload"] == {
        "persona_id": "persona-default",
        "added_count": 1,
        "diary_id": None,
        "new_milestone": "first_memory",
    }
    memories = store.list_memories("persona-default")
    assert [m["summary"] for m in memories] == ["喜欢无声推理"]
    pending = store.list_messages("persona-default", unconsolidated_only=True)
    assert [m["session_id"] for m in pending] == ["another-session"]


async def test_cancel_event_interrupts_blocked_stream(tmp_path: Path) -> None:
    started = asyncio.Event()
    cancel_event = asyncio.Event()
    closed = asyncio.Event()

    class WaitingLLM(FakeStreamLLM):
        async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
            try:
                yield "已发送。"
                started.set()
                await asyncio.Future()
            finally:
                closed.set()

    app = create_app(Settings(data_dir=tmp_path), WaitingLLM())
    task = asyncio.create_task(app.state.chat_orchestrator.handle_chat_turn(
        "persona-default", "session", "你好", cancel_event=cancel_event,
    ))
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        cancel_event.set()
        done, _ = await asyncio.wait({task}, timeout=1)
        assert task in done, "The turn waited for another provider delta after cancellation"
        result = task.result()
        assert result["full_text"] == "已发送。" and result["interrupted"] is True
        assert closed.is_set()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_default_consolidation_waits_for_twelve_user_turns(
    tmp_path: Path,
) -> None:
    app = create_app(Settings(data_dir=tmp_path), ConsolidatingLLM())
    orchestrator = app.state.chat_orchestrator
    store = app.state.memory_store
    events: list[tuple[str, dict]] = []

    async def emit(kind: str, payload: dict) -> None:
        if kind == "memory.updated":
            events.append((kind, payload))

    for i in range(11):
        await orchestrator.handle_chat_turn("persona-default", "session", f"讨论 {i}", emit=emit)
    assert len(store.list_messages("persona-default", "session", unconsolidated_only=True)) == 22
    assert events == []

    await orchestrator.handle_chat_turn("persona-default", "session", "最后一轮", emit=emit)
    assert len(events) == 1 and events[0][1]["added_count"] == 1
    assert store.list_messages("persona-default", "session", unconsolidated_only=True) == []


def test_session_close_consolidates_below_turn_threshold(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token=""), ConsolidatingLLM())
    store = app.state.memory_store
    handler_finished = Event()

    async def tracked_app(scope: Scope, receive: Receive, send: Send) -> None:
        await app(scope, receive, send)
        handler_finished.set()

    with TestClient(tracked_app).websocket_connect(
        "/ws/v1/session/persona-default",
    ) as ws:
        _send(ws, "chat.send", "learn", text="喜欢无声推理")
        _receive_through(ws, "chat.done")
        assert store.list_memories("persona-default") == []
        assert len(store.list_messages("persona-default", unconsolidated_only=True)) == 2
        # Let the ASGI handler finish before TestClient cancels its scope.
        ws.close()
        assert handler_finished.wait(timeout=5)
    assert [m["summary"] for m in store.list_memories("persona-default")] == ["喜欢无声推理"]
    assert store.list_messages("persona-default", unconsolidated_only=True) == []


async def test_trait_only_consolidation_notifies_without_adding_memories(
    tmp_path: Path,
) -> None:
    class TraitLLM(FakeStreamLLM):
        async def complete(
            self, slot: str, messages: list[dict], json_mode: bool = False,
        ) -> str:
            return (
                '{"memories": [], "taste_traits": [{"category": "pacing_pref", '
                '"label": "喜欢慢节奏", "confidence": 0.95}], "supersede_ids": []}'
            )

    app = create_app(Settings(data_dir=tmp_path), TraitLLM())
    orchestrator = app.state.chat_orchestrator
    orchestrator.consolidation_threshold = 1
    events: list[tuple[str, dict]] = []

    async def emit(kind: str, payload: dict) -> None:
        events.append((kind, payload))

    await orchestrator.handle_chat_turn("persona-default", "session", "喜欢慢节奏", emit=emit)
    assert app.state.memory_store.list_taste_traits("persona-default")[0]["label"] == "喜欢慢节奏"
    assert events[-1] == ("memory.updated", {
        "persona_id": "persona-default", "added_count": 0,
        "diary_id": None, "new_milestone": None,
    })
