import asyncio
import json
from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from app.chat.orchestrator import ChatOrchestrator
from app.config import Settings
from app.llm.router import ToolCall, ToolTurnResponse
from app.main import create_app
from app.mcp.models import McpToolResult, McpToolSpec
from app.watch.models import (
    ProactiveReaction, WatchContextSnapshot, WatchKeyframeUpdate,
    WatchStateUpdate, WatchSubtitleWindowUpdate,
)


class WatchLLM:
    def __init__(self) -> None:
        self.prompts: list[list[dict]] = []
        self.memory_transcripts: list[list[dict]] = []

    async def embed(self, text: str) -> None:
        return None

    async def stream(self, slot: str, messages: list[dict]):
        self.prompts.append([dict(message) for message in messages])
        name = "乙" if "观影伴侣乙" in messages[0]["content"] else "甲"
        yield f"[emotion:happy|gesture:nod] {name}的独立评论。"

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        transcript = json.loads(messages[-1]["content"])["transcript"]
        self.memory_transcripts.append(transcript)
        comments = [row["content"] for row in transcript if row["role"] == "assistant"]
        return json.dumps({
            "memories": [{"kind": "episodic", "summary": comment} for comment in comments],
            "taste_traits": [], "supersede_ids": [],
        }, ensure_ascii=False)


class WatchService:
    """Test double for external watch inference; WS routing and DB are real."""
    def __init__(self, participants: list[dict] | None = None) -> None:
        self.participants = participants or [
            {"persona_id": "persona-default", "name": "甲", "role_order": 0},
        ]
        self.updates: list[Any] = []
        self.reasons: list[tuple[str, str | None, float]] = []
        self.context_calls: list[str] = []
        self.mode = "balanced"

    def get_session(self, session_id: str) -> dict | None:
        if session_id != "watch-1":
            return None
        return {"id": session_id, "persona_id": "persona-default", "status": "active"}

    def list_participants(self, session_id: str) -> list[dict]:
        return self.participants

    def update_state(self, update: WatchStateUpdate) -> dict:
        self.updates.append(update)
        return {"id": update.watch_session_id}

    def ingest_subtitle_window(self, update: WatchSubtitleWindowUpdate) -> dict:
        self.updates.append(update)
        return {"id": update.watch_session_id}

    async def ingest_keyframe(self, update: WatchKeyframeUpdate) -> dict:
        self.updates.append(update)
        return {"id": update.watch_session_id}

    def set_proactive_mode(self, session_id: str, mode: str) -> dict:
        self.mode = mode
        self.updates.append((session_id, mode))
        return {"id": session_id}

    def build_watch_context(self, session_id: str, **options: Any) -> WatchContextSnapshot:
        self.context_calls.append(session_id)
        return WatchContextSnapshot(
            watch_session_id=session_id, media_title="测试片", episode_label="第一集",
            position_ms=1000, duration_ms=10000, is_playing=True, proactive_mode=self.mode,
            prompt_block="当前已播放字幕：钥匙不见了。严禁剧透1000ms之后的内容。",
        )

    async def maybe_generate_proactive(
        self, session_id: str, *, persona_id: str | None = None,
        reason: str = "state", diff_score: float = 0.0,
    ) -> list[ProactiveReaction]:
        self.reasons.append((reason, persona_id, diff_score))
        if self.mode == "quiet":
            return []
        return [ProactiveReaction(
            persona_id="persona-default", persona_name="甲", text="这把钥匙很可疑。",
            playback_ms=1000, control_suggestion={"action": "pause", "reason": "一起推理一下"},
        )]


class FakeTTS:
    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        return b"fake-mp3", "mp3"


def watch_app(
    tmp_path: Path, llm: WatchLLM | None = None, *, room: bool = False, tts: Any = None,
):
    llm = llm or WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm, tts)
    with closing(app.state.db.connect()) as conn, conn:
        conn.execute("UPDATE personas SET name = ? WHERE id = ?", ("甲", "persona-default"))
        if room:
            conn.execute(
                "INSERT INTO personas(id, name, system_persona, speaking_style) VALUES (?, ?, ?, ?)",
                ("persona-b", "乙", "另一种视角", "简短"),
            )
        conn.execute(
            "INSERT INTO watch_sessions(id, persona_id, client_type, media_ref_json) VALUES (?, ?, ?, ?)",
            ("watch-1", "persona-default", "web_local", "{}"),
        )
        participants = [
            {"persona_id": "persona-default", "name": "甲", "role_order": 0},
        ]
        if room:
            participants.append({"persona_id": "persona-b", "name": "乙", "role_order": 1})
        for participant in participants:
            conn.execute(
                "INSERT INTO watch_session_participants(watch_session_id, persona_id, role_order) VALUES (?, ?, ?)",
                ("watch-1", participant["persona_id"], participant["role_order"]),
            )
    app.state.watch_service = WatchService(list(reversed(participants)))
    app.state.chat_orchestrator.watch_service = app.state.watch_service
    return app


def send(ws: WebSocketTestSession, kind: str, message_id: str = "event", **payload: Any) -> None:
    ws.send_json({"type": kind, "id": message_id, "ts": 1, "payload": payload})


def through(ws: WebSocketTestSession, kind: str, *, count: int = 1) -> list[dict]:
    events = []
    for _ in range(60):
        event = ws.receive_json()
        assert set(event) == {"type", "id", "ts", "payload"}
        events.append(event)
        assert event["type"] != "error" or kind == "error", event
        if event["type"] == kind:
            count -= 1
            if count == 0:
                return events
    pytest.fail(f"No {kind!r} received")


async def test_watch_turn_emits_thinking_then_streaming_status(tmp_path: Path) -> None:
    llm = WatchLLM()
    app = watch_app(tmp_path, llm)
    events: list[tuple[str, dict]] = []

    async def emit(kind: str, payload: dict) -> None:
        events.append((kind, payload))

    result = await app.state.chat_orchestrator.handle_chat_turn(
        "persona-default", "session", "你好", watch_session_id="watch-1", emit=emit, turn_id="turn",
    )
    assert [payload["stage"] for kind, payload in events if kind == "chat.status"] == [
        "thinking", "streaming",
    ]
    assert events[0][0] == "chat.status" and events[0][1]["turn_id"] == "turn"
    # Thinking is driven by chat.status; preserve the exact legacy avatar list.
    assert not any(payload.get("emotion") == "thinking" for kind, payload in events if kind == "avatar.command")
    assert result["full_text"] == "甲的独立评论。"
    assert "当前已播放字幕：钥匙不见了" in llm.prompts[0][0]["content"]
    assert "严禁提及、暗示或剧透当前播放进度之后的内容" in llm.prompts[0][0]["content"]
    assert app.state.watch_service.context_calls == ["watch-1"]
    assert [row["watch_session_id"] for row in app.state.memory_store.list_messages("persona-default")] == [
        "watch-1", "watch-1",
    ]


class ToolLLM(WatchLLM):
    async def complete_with_tools(self, slot: str, messages: list[dict], tools: list[dict]):
        if not any(message["role"] == "tool" for message in messages):
            return ToolTurnResponse(tool_calls=(ToolCall("lookup", "web__search", {"query": "facts"}),))
        return ToolTurnResponse(content="[emotion:happy] 已核对资料。")


class Tools:
    async def list_available_tools(self):
        return [McpToolSpec(
            "web__search", "web_search", "web", "资料库",
            input_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        )], []

    async def execute_tool(self, name: str, arguments: dict):
        return McpToolResult(True, "Verified facts")


async def test_thinking_tooling_streaming_status_precedes_completion(tmp_path: Path) -> None:
    app = watch_app(tmp_path, ToolLLM())
    events: list[tuple[str, dict]] = []
    app.state.chat_orchestrator.tool_manager = Tools()

    async def emit(kind: str, payload: dict) -> None:
        events.append((kind, payload))

    await app.state.chat_orchestrator.handle_chat_turn("persona-default", "session", "查一下", emit=emit)
    assert [payload["stage"] for kind, payload in events if kind == "chat.status"] == [
        "thinking", "tooling", "streaming",
    ]
    assert next(index for index, (kind, _) in enumerate(events) if kind == "chat.status") == 0
    assert events[-1][0] == "chat.done"


@pytest.mark.parametrize("phase", ["thinking", "tooling"])
def test_client_turn_id_interrupts_before_first_delta(tmp_path: Path, phase: str) -> None:
    started, cancelled = Event(), Event()

    class WaitingLLM(ToolLLM):
        async def complete_with_tools(self, *args: Any):
            if phase == "thinking":
                started.set()
                try:
                    await asyncio.Future()
                finally:
                    cancelled.set()
            return ToolTurnResponse(tool_calls=(ToolCall("lookup", "web__search", {"query": "facts"}),))

    class WaitingTools(Tools):
        async def execute_tool(self, *args: Any):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

    app = watch_app(tmp_path, WaitingLLM())
    app.state.chat_orchestrator.tool_manager = WaitingTools()
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        send(ws, "chat.send", "client-turn", text="查一下")
        initial = through(ws, "chat.status")
        assert initial[0]["payload"]["stage"] == "thinking"
        assert initial[0]["payload"]["turn_id"] == "client-turn"
        assert started.wait(timeout=3)
        send(ws, "audio.interrupt", turn_id="client-turn")
        events = through(ws, "chat.done")
        assert events[-1]["payload"]["turn_id"] == "client-turn"
        assert events[-1]["payload"]["interrupted"] is True
        assert not any(event["type"] == "chat.delta" for event in events)
        assert cancelled.is_set()


def test_watch_events_push_reactions_and_control_suggestions(tmp_path: Path) -> None:
    app = watch_app(tmp_path)
    service = app.state.watch_service
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        for kind, payload in [
            ("watch.state", {"position_ms": 1000, "duration_ms": 10000, "is_playing": True}),
            ("watch.subtitle_window", {"position_ms": 1000, "cues": [{"start_ms": 100, "end_ms": 900, "text": "钥匙"}]}),
            ("watch.keyframe", {"position_ms": 1000, "image_base64": "ZmFrZQ==", "diff_score": 0.8}),
        ]:
            send(ws, kind, watch_session_id="watch-1", **payload)
            events = through(ws, "watch.control_suggestion")
            assert [event["type"] for event in events] == [
                "danmaku.push", "avatar.command", "watch.control_suggestion",
            ]
            assert events[0]["payload"]["watch_session_id"] == "watch-1"
            assert events[0]["payload"]["persona_id"] == "persona-default"
            assert events[-1]["payload"]["action"] == "pause"
        send(ws, "watch.proactive_mode", watch_session_id="watch-1", mode="quiet")
        # A following chat.done is an ordering barrier for the synchronous mode update.
        send(ws, "chat.send", text="保持安静", watch_session_id="watch-1")
        through(ws, "chat.done")
        assert service.mode == "quiet"
    assert isinstance(service.updates[0], WatchStateUpdate)
    assert isinstance(service.updates[1], WatchSubtitleWindowUpdate)
    assert isinstance(service.updates[2], WatchKeyframeUpdate)
    assert [reason for reason, _, _ in service.reasons] == ["state", "subtitle_window", "keyframe"]
    assert service.reasons[-1][2] == 0.8


@pytest.mark.parametrize("room", [False, True])
def test_keyframe_reports_only_explicit_vision_status_before_reactions(tmp_path: Path, room: bool) -> None:
    app = watch_app(tmp_path, room=room)
    path = "watch/room/watch-1" if room else "session/persona-default"

    async def ingest(update: WatchKeyframeUpdate) -> dict:
        return {
            "status": "active", "vision_status": status, "duration_ms": 9_999_999,
            "visual_note": "private note", "image_base64": update.image_base64, "error": "private error",
        }

    app.state.watch_service.ingest_keyframe = ingest
    with TestClient(app).websocket_connect(f"/ws/v1/{path}?token=tok") as ws:
        for status in ("ready", "unavailable", "timeout", "failed", "empty", "duplicate", "unknown"):
            send(ws, "watch.keyframe", watch_session_id="watch-1", position_ms=1500, image_base64="ZmFrZQ==")
            events = through(ws, "watch.control_suggestion")
            if status != "unknown":
                event = events.pop(0)
                assert event["type"] == "watch.vision"
                payload = event["payload"]
                duration = payload.pop("duration_ms")
                assert type(duration) is int and 0 <= duration < 9_999_999
                assert payload == {"watch_session_id": "watch-1", "position_ms": 1500, "status": status}
            assert [event["type"] for event in events] == [
                "danmaku.push", "avatar.command", "watch.control_suggestion",
            ]


def test_bad_watch_payloads_and_unknown_sessions_keep_connection(tmp_path: Path) -> None:
    app = watch_app(tmp_path)
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        for kind, payload in [
            ("watch.state", {"watch_session_id": "missing", "position_ms": 100}),
            ("watch.state", {"watch_session_id": "watch-1", "position_ms": "100"}),
            ("watch.subtitle_window", {"watch_session_id": "watch-1", "position_ms": -1}),
            ("watch.keyframe", {"watch_session_id": "watch-1", "position_ms": 0, "image_base64": ""}),
            ("watch.proactive_mode", {"watch_session_id": "watch-1", "mode": "noisy"}),
            ("chat.send", {"text": "你好", "watch_session_id": "missing"}),
        ]:
            send(ws, kind, **payload)
            error = through(ws, "error")[-1]["payload"]
            assert set(error) == {"code", "message", "retryable"}
            assert error["retryable"] is False
        send(ws, "chat.send", "valid", text="你好")
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "valid"


def test_chat_watch_session_prompt_is_spoiler_locked_and_linked(tmp_path: Path) -> None:
    llm = WatchLLM()
    app = watch_app(tmp_path, llm)
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        send(ws, "chat.send", "watch-chat", text="谁拿走了钥匙？", watch_session_id="watch-1")
        events = through(ws, "chat.done")
    assert events[-1]["payload"]["turn_id"] == "watch-chat"
    assert "当前已播放字幕：钥匙不见了" in llm.prompts[0][0]["content"]
    assert "严禁提及、暗示或剧透当前播放进度之后的内容" in llm.prompts[0][0]["content"]
    assert {row["watch_session_id"] for row in app.state.memory_store.list_messages("persona-default")} == {"watch-1"}


@pytest.mark.parametrize("path, token, code", [
    ("watch-1", "wrong", 4401),
    ("missing", "tok", 4404),
])
def test_room_rejects_invalid_handshakes(tmp_path: Path, path: str, token: str, code: int) -> None:
    app = watch_app(tmp_path, room=True)
    with pytest.raises(WebSocketDisconnect) as failure:
        with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{path}?token={token}"):
            pytest.fail("Invalid room handshake accepted")
    assert failure.value.code == code


def test_room_personas_take_turns_with_isolated_messages_and_memories(tmp_path: Path) -> None:
    llm = WatchLLM()
    app = watch_app(tmp_path, llm, room=True, tts=FakeTTS())
    store = app.state.memory_store
    store.add_memory("persona-default", "fact", "甲的秘密")
    store.add_memory("persona-b", "fact", "乙的秘密")
    finished = Event()

    async def tracked_app(scope, receive, send_frame):
        await app(scope, receive, send_frame)
        finished.set()

    with TestClient(tracked_app).websocket_connect("/ws/v1/watch/room/watch-1?token=tok") as ws:
        send(ws, "chat.send", "round-1", text="聊聊钥匙", use_tools=False, request_tts=True)
        events = through(ws, "chat.done", count=2)
        done = [event["payload"] for event in events if event["type"] == "chat.done"]
        assert [payload["persona_id"] for payload in done] == ["persona-default", "persona-b"]
        assert all(payload["turn_id"] == "round-1" for payload in done)
        statuses = [
            (event["payload"]["persona_id"], event["payload"]["stage"])
            for event in events if event["type"] == "chat.status"
        ]
        assert statuses == [
            ("persona-default", "thinking"), ("persona-default", "streaming"),
            ("persona-b", "thinking"), ("persona-b", "streaming"),
        ]
        voice = [event["payload"] for event in events if event["type"] == "voice.chunk"]
        assert [(payload["persona_id"], payload["text"]) for payload in voice] == [
            ("persona-default", "甲的独立评论。"), ("persona-b", "乙的独立评论。"),
        ]
        assert all(payload["watch_session_id"] == "watch-1" for payload in voice)
        for event in events:
            assert event["payload"]["persona_id"] in {"persona-default", "persona-b"}
            assert event["payload"]["persona_name"] in {"甲", "乙"}
        # Addressing one participant must not append anything to the other persona.
        send(ws, "chat.send", "targeted", text="只问乙", target_persona_id="persona-b", use_tools=False)
        targeted = through(ws, "chat.done")[-1]["payload"]
        assert targeted["persona_id"] == "persona-b"
        ws.close()
        assert finished.wait(timeout=5)

    first = store.list_messages("persona-default")
    second = store.list_messages("persona-b")
    assert [row["content"] for row in first] == ["聊聊钥匙", "甲的独立评论。"]
    assert [row["content"] for row in second] == ["聊聊钥匙", "乙的独立评论。", "只问乙", "乙的独立评论。"]
    assert all(row["watch_session_id"] == "watch-1" for row in [*first, *second])
    assert all(row["persona_id"] == "persona-default" for row in first)
    assert all(row["persona_id"] == "persona-b" for row in second)
    assert "甲的秘密" in llm.prompts[0][0]["content"]
    assert "乙的秘密" not in llm.prompts[0][0]["content"]
    assert "乙的秘密" in llm.prompts[1][0]["content"]
    assert "甲的秘密" not in llm.prompts[1][0]["content"]
    assert "甲的独立评论。" in llm.prompts[1][0]["content"]
    assert [message["content"] for message in llm.prompts[1][1:]] == ["聊聊钥匙"]
    assert {row["summary"] for row in store.list_memories("persona-default")} == {"甲的秘密", "甲的独立评论。"}
    assert {row["summary"] for row in store.list_memories("persona-b")} == {"乙的秘密", "乙的独立评论。"}
    assert len(llm.memory_transcripts) == 2
    # Flush ordering is not part of the protocol; each transcript must contain
    # only the owning persona's assistant remarks in either traversal order.
    assert {
        frozenset(row["content"] for row in transcript if row["role"] == "assistant")
        for transcript in llm.memory_transcripts
    } == {frozenset({"甲的独立评论。"}), frozenset({"乙的独立评论。"})}


def test_room_watch_events_and_invalid_target_do_not_drop_connection(tmp_path: Path) -> None:
    app = watch_app(tmp_path, room=True)
    with TestClient(app).websocket_connect("/ws/v1/watch/room/watch-1?token=tok") as ws:
        send(ws, "watch.state", watch_session_id="watch-1", position_ms=1000)
        through(ws, "watch.control_suggestion")
        send(ws, "chat.send", text="你好", target_persona_id="missing")
        assert through(ws, "error")[-1]["payload"]["retryable"] is False
        send(ws, "watch.state", watch_session_id="missing", position_ms=1000)
        assert through(ws, "error")[-1]["payload"]["retryable"] is False
        send(ws, "chat.send", "recovered", text="问甲", target_persona_id="persona-default", use_tools=False)
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "recovered"


def test_oversized_client_turn_id_gets_server_fallback(tmp_path: Path) -> None:
    app = watch_app(tmp_path)
    message_id = "x" * 129
    with TestClient(app).websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        send(ws, "chat.send", message_id, text="你好")
        events = through(ws, "chat.done")
        fallback = events[-1]["payload"]["turn_id"]
        assert fallback and len(fallback) <= 128 and fallback != message_id
        assert all(event["payload"].get("turn_id", fallback) == fallback for event in events)
        for blank in ("", "   "):
            send(ws, "chat.send", blank, text="仍保持连接")
            error = through(ws, "error")[-1]["payload"]
            assert error["code"] == "invalid_message"
            assert error["retryable"] is False
        send(ws, "chat.send", "valid-after-blank", text="仍然可用")
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "valid-after-blank"
