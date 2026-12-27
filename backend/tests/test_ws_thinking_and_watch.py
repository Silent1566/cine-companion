import asyncio
import json
import logging
from contextlib import closing
from pathlib import Path
from threading import Event
from typing import Any
from uuid import UUID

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


def test_pc_question_can_use_local_subtitle_without_routing_image_to_chat(tmp_path: Path, monkeypatch) -> None:
    class ChatOnly(WatchLLM):
        configured_slots = {"chat"}

    reads = []

    async def offline(image: str) -> str:
        reads.append(image)
        return "庭前柳树绿油油"

    monkeypatch.setattr("app.watch.vision.read_local_subtitle", offline, raising=False)
    llm = ChatOnly()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    point = {"watch_session_id": sid, "position_ms": 42_000}
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", "pc-42-1", **point, reason="user_ask", image_base64="ZmFrZQ==")
        send(ws, "chat.send", "turn-1", text="这是什么诗？", use_tools=False)
        events = through(ws, "chat.done")
        assert reads == ["ZmFrZQ=="]
        prompt = llm.prompts[0][0]["content"]
        assert "硬字幕识别，可能有误：庭前柳树绿油油" in prompt
        assert "image_url" not in str(llm.prompts) and "ZmFrZQ==" not in str(llm.prompts)
        result = next(e["payload"] for e in events if e["type"] == "watch.vision")
        assert result["frame_id"] == "pc-42-1" and result["status"] == "unavailable"
        assert result["local_ocr"] and result["subtitle_source"] == "hard" and not result["has_description"]
        assert "庭前" not in str(result) and "ZmFrZQ==" not in str(result)
        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", "pc-42-2", **point, reason="change", image_base64="ZmFrZQ==")
        feedback = through(ws, "watch.vision")[-1]["payload"]
        assert reads == ["ZmFrZQ=="] and feedback["subtitle_source"] == "none"
        assert feedback["frame_id"] == "pc-42-2" and not feedback.get("local_ocr")
        send(ws, "chat.send", "turn-2", text="现在呢？", use_tools=False)
        through(ws, "chat.done")
        assert "庭前柳树" not in llm.prompts[-1][0]["content"]


@pytest.mark.parametrize(("failure", "code"), [
    ("stale", "invalid_watch_payload"),
    ("malformed", "invalid_payload"),
    ("storage", "watch_failed"),
])
def test_pc_rejected_state_blocks_old_frame_until_resync(tmp_path: Path, monkeypatch, failure, code) -> None:
    from unittest.mock import AsyncMock

    class ChatOnly(WatchLLM):
        configured_slots = {"chat"}

    monkeypatch.setattr("app.watch.vision.read_local_subtitle", AsyncMock(return_value="旧画面硬字幕"))
    llm = ChatOnly()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "夜航"}, proactive_mode="quiet")["id"]
    point = dict(watch_session_id=sid, position_ms=42_000, timeline_revision=1)
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", **point, reason="user_ask", image_base64="ZmFrZQ==")
        send(ws, "chat.send", "first", text="看到了什么？", use_tools=False)
        through(ws, "chat.done")
        assert "旧画面硬字幕" in llm.prompts[-1][0]["content"]
        # A successful heartbeat before the rejected state must not authorize chat.
        send(ws, "watch.state", **point)
        send(ws, "watch.keyframe", "heartbeat", **point, reason="user_ask", image_base64="ZmFrZQ==")
        assert through(ws, "watch.vision")[-1]["payload"]["local_ocr"]

        with monkeypatch.context() as patch:
            bad = point.copy()
            if failure == "storage":
                def fail(update):
                    raise RuntimeError("private failure")

                patch.setattr(service, "update_state", fail)
            elif failure == "stale":
                bad["timeline_revision"] = 0
            else:
                bad["position_ms"] = -1
            send(ws, "watch.state", **bad)
            error = through(ws, "error")[-1]["payload"]
            assert error["code"] == code and "turn_id" not in error

        # Even a valid window at the old position cannot repair a failed state.
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "blocked", text="现在呢？", use_tools=False)
        for _ in range(60):
            event = ws.receive_json()
            if event["type"] in {"error", "chat.done"}:
                break
        assert len(llm.prompts) == 1
        assert event["type"] == "error" and event["payload"]["code"] == "watch_state_required"
        assert event["payload"]["turn_id"] == "blocked" and event["payload"]["retryable"] is True

        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "recovered", text="重试", use_tools=False)
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "recovered"
        assert len(llm.prompts) == 2 and "旧画面硬字幕" not in llm.prompts[-1][0]["content"]
        send(ws, "chat.send", "again", text="没有新状态", use_tools=False)
        error = through(ws, "error")[-1]["payload"]
        assert error["code"] == "watch_state_required" and error["turn_id"] == "again"


def test_pc_viewer_snapshot_dropped_on_malformed_state_and_disconnect(tmp_path: Path) -> None:
    llm = WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    media = {"title": "雨声", "media_key": "webhtv:abc", "media_type": "tv", "episode": 3, "episode_label": "E03 雨夜"}
    sid = service.create_session("persona-default", "webhtv_pc", media, proactive_mode="quiet")["id"]
    point = dict(watch_session_id=sid, position_ms=16000, media_ref=media)
    hints = {"media_key": media["media_key"], "items": [{"at_ms": 16000, "text": "注意台灯"}]}
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        for i in (1, 2):
            send(ws, "watch.state", **point, matched_danmaku=hints)
            send(ws, "chat.send", f"ask-{i}", text="刚才怎么样", use_tools=False)
            through(ws, "chat.done")
            assert "注意台灯" in str(llm.prompts[-1])
            assert service.build_watch_context(sid).matched_danmaku
            if i == 1:
                send(ws, "watch.state", **point, matched_danmaku={**hints, "bad": True})
                assert through(ws, "error")[-1]["payload"]["code"] == "invalid_payload"
                assert not service.build_watch_context(sid).matched_danmaku
                send(ws, "chat.send", "stale", text="这集呢", use_tools=False)
                assert through(ws, "error")[-1]["payload"]["code"] == "watch_state_required"
    assert not service.build_watch_context(sid).matched_danmaku


def test_buddy_local_strip_is_previous_evidence_only(tmp_path: Path, monkeypatch) -> None:
    llm = WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "暮雪", "media_key": "ep1"}, proactive_mode="quiet")["id"]
    recorded = Event()
    original = service.remember_ocr

    async def local(width, height, pixels):
        assert (width, height, len(pixels)) == (320, 64, 320 * 64)
        return "诗是青禾送的"

    def capture(*args):
        original(*args)
        recorded.set()

    monkeypatch.setattr("app.api.ws_session.read_local_strip", local)
    monkeypatch.setattr(service, "remember_ocr", capture)
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        point = {"watch_session_id": sid, "position_ms": 5000}
        send(ws, "watch.state", **point, spoiler_guard=False)
        send(ws, "watch.subtitle_sample", **point, width=320, height=64, gray8="AAAA" * 6826 + "AAA=")
        assert recorded.wait(2)
        assert "青禾" not in service.build_watch_context(sid).prompt_block
        send(ws, "watch.state", **{**point, "position_ms": 8000}, spoiler_guard=False, user_turn=True)
        send(ws, "chat.send", "second", text="谁送的诗？", intent="plot")
        through(ws, "chat.done")
        assert "诗是青禾送的" in str(llm.prompts[-1])
        assert "AAAA" not in str(llm.prompts)


def test_buddy_viewer_echo_does_not_become_dialogue(tmp_path: Path) -> None:
    class Echo(WatchLLM):
        async def stream(self, slot, messages):
            self.prompts.append(messages)
            yield "镜头里有伞。评论写了测试暗"
            yield "号朱砂。"

    llm = Echo()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "渡口", "media_key": "ep"}, proactive_mode="quiet")["id"]
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        point = {"watch_session_id": sid, "position_ms": 5000, "user_turn": True, "spoiler_guard": False}
        send(ws, "watch.state", **point, matched_danmaku={"media_key": "ep", "items": [{"text":"测试暗号朱砂", "at_ms": 4200}]})
        send(ws, "chat.send", "first", text="有伞吗？")
        output = through(ws, "chat.done")
        assert "测试暗号朱砂" in str(llm.prompts[-1])
        assert "测试暗号朱砂" not in output[-1]["payload"]["full_text"]
        assert "测试暗号朱砂" not in "".join(e["payload"]["delta"] for e in output if e["type"] == "chat.delta")
        send(ws, "watch.state", **point)
        send(ws, "chat.send", "second", text="什么颜色？", reply_to="first")
        through(ws, "chat.done")
        assert "测试暗号朱砂" not in str(llm.prompts[-1])


def test_buddy_thread_prompt_and_policy_boundary(tmp_path: Path) -> None:
    llm = WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    media = {"media_key": "show:4", "title": "海风", "media_type": "tv", "episode": 4, "tmdb_id": 77}
    sid = service.create_session("persona-default", "webhtv_pc", media, proactive_mode="quiet")["id"]
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        def state(at, guard=False, cues=()):
            point = {"watch_session_id": sid, "position_ms": at}
            send(ws, "watch.state", **point, spoiler_guard=guard, user_turn=True)
            send(ws, "watch.subtitle_window", **point, cues=list(cues))

        def ask(key, text, **kw):
            send(ws, "chat.send", key, text=text, use_tools=False, **kw)
            through(ws, "chat.done")
            return "\n".join(m["content"] for m in llm.prompts[-1])

        state(1000)
        first = ask("first", "谁送的诗？", intent="plot")
        assert "按提问范围" in first and "禁止透露" not in first
        state(6000, cues=[{"start_ms": 2000, "end_ms": 5000, "text": "青禾送的诗"},
                          {"start_ms": 7000, "end_ms": 8000, "text": "未来原文"}])
        state(9000, cues=[{"start_ms": 8100, "end_ms": 8500, "text": "明天的天气"}])
        follow = ask("retry", "现在知道了吗？", intent="follow")
        assert "青禾送的诗" in follow and "谁送的诗" in follow and "历史" in follow
        assert "未来原文" not in follow
        state(9200)
        quote = ask("quote", "为什么？", reply_to="first")
        assert "引用" in quote and "独立评论" in quote
        state(9300)
        final = ask("last", "结局和蓝莓暗号呢？", episode_overview="银杏树下相会")
        assert "银杏树下相会" in final and "严格防剧透" not in final
        state(9400, guard=True)
        guarded = ask("guard", "后来呢？", reply_to="last", episode_overview="未来透底")
        assert "严格防剧透" in guarded and "蓝莓暗号" not in guarded and "未来透底" not in guarded
        assert "独立评论" not in guarded
        state(9600, guard=False)
        state(500, guard=False)
        assert "青禾" not in ask("rewound", "谁送的诗？")


def test_buddy_guard_preserves_quiet_interval_not_quotes(tmp_path: Path, monkeypatch) -> None:
    from app.watch.buddy import BuddyThread

    class Friend(WatchLLM):
        configured_slots = {"chat"}
        calls = []

        async def complete(self, slot, messages, **kwargs):
            if slot != "chat":
                return await super().complete(slot, messages, **kwargs)
            self.calls.append(messages)
            return "这条围巾又出现了！" if len(self.calls) == 1 else "他还在等那班车！"

    now = [100.0]
    monkeypatch.setattr("app.watch.buddy.monotonic", lambda: now[0])
    done = Event()
    react = BuddyThread.react

    async def observed(self, *args):
        try:
            return await react(self, *args)
        finally:
            done.set()

    monkeypatch.setattr(BuddyThread, "react", observed)
    llm = Friend()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "渡口", "media_key": "ep"},
    )["id"]
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        def sync(at, end, guard):
            done.clear()
            point = {"watch_session_id": sid, "position_ms": at}
            send(ws, "watch.state", **point, spoiler_guard=guard)
            send(ws, "watch.subtitle_window", **point, cues=[
                {"start_ms": end - 500, "end_ms": end, "text": "我的围巾" if end == 4000 else "末班车到了"},
            ])
            assert done.wait(2)

        sync(5000, 4000, False)
        initial = through(ws, "danmaku.push")[-1]["payload"]
        sync(5000, 4000, True)
        assert len(llm.calls) == 1
        sync(7000, 6500, True)
        assert len(llm.calls) == 1
        now[0] += 50
        sync(7500, 4000, True)
        assert len(llm.calls) == 1
        sync(8000, 7800, True)
        assert len(llm.calls) == 2
        assert "末班车" in str(llm.calls[-1])
        through(ws, "danmaku.push")
        send(ws, "watch.state", watch_session_id=sid, position_ms=8200, spoiler_guard=True, user_turn=True)
        send(ws, "chat.send", "quote", text="怎么说？", reply_to=initial["message_id"])
        through(ws, "chat.done")
        assert initial["text"] not in str(llm.prompts[-1])


def test_buddy_private_reply_and_typing(tmp_path: Path) -> None:
    class Friend(WatchLLM):
        configured_slots = {"chat"}
        calls = []

        async def stream(self, slot, messages):
            self.prompts.append(messages)
            yield "还不确定是谁送的。"

        async def complete(self, slot, messages, **kwargs):
            if slot != "chat":
                return await super().complete(slot, messages)
            self.calls.append(messages)
            return "刚才那首诗，是青禾送的！"

    llm = Friend()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "海风", "media_key": "ep"})["id"]
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        def sync(at, **opts):
            send(ws, "watch.state", watch_session_id=sid, position_ms=at, spoiler_guard=False, **opts)
            send(ws, "watch.subtitle_window", watch_session_id=sid, position_ms=at,
                 cues=[] if at < 5000 else [{"start_ms": 4500, "end_ms": 5000, "text": "青禾送的诗"}])

        sync(1000, user_turn=True)
        send(ws, "chat.send", "original", text="谁送的诗？", intent="plot", use_tools=False)
        through(ws, "chat.done")
        send(ws, "watch.typing", watch_session_id=sid, typing=True)
        sync(6000, typing=True)
        send(ws, "bad.type")
        assert through(ws, "error")[-1]["payload"]["code"] == "unknown_message_type"
        assert not llm.calls
        send(ws, "watch.typing", watch_session_id=sid, typing=False)
        sync(7000)
        event = through(ws, "danmaku.push")[-1]["payload"]
        assert event["message_id"] and "青禾" in event["text"]
        material = str(llm.calls[0])
        assert "谁送的诗" in material and "青禾送的诗" in material and "禁止透露" in material
        sync(8000, user_turn=True)
        send(ws, "chat.send", "respond", text="为什么？", reply_to=event["message_id"], use_tools=False)
        through(ws, "chat.done")
        assert event["text"] in str(llm.prompts[-1])


def test_pc_turn_uses_just_this_window_and_optional_frame(tmp_path: Path) -> None:
    class VisionLLM(WatchLLM):
        configured_slots = {"vision"}

        async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
            if slot == "vision":
                # Yield so chat can race the in-flight frame on the very same socket.
                await asyncio.sleep(0)
                return '{"hard_subtitle":"窗外见","visual_description":"白色台灯"}'
            return await super().complete(slot, messages, json_mode)

    llm = VisionLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "夜航"}, proactive_mode="quiet")["id"]
    point = {"watch_session_id": sid, "position_ms": 42_000}
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[{"start_ms": 40_000, "end_ms": 41_000, "text": "钥匙呢"}])
        send(ws, "watch.keyframe", **point, reason="user_ask", image_base64="ZmFrZQ==")
        send(ws, "chat.send", "first", text="这一幕呢", use_tools=False)
        events = through(ws, "chat.done")
        first = llm.prompts[0][0]["content"]
        assert all(word in first for word in ("钥匙呢", "窗外见", "白色台灯"))
        feedback = next(e["payload"] for e in events if e["type"] == "watch.vision")
        assert feedback["subtitle_source"] == "hard" and feedback["has_description"] is True
        assert feedback["frame_id"] == "event" and not feedback.get("local_ocr")
        assert "白色台灯" not in str(feedback) and "窗外见" not in str(feedback)
        # The same paused position is not permission to reuse the last turn.
        send(ws, "watch.state", **point)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "second", text="现在呢", use_tools=False)
        through(ws, "chat.done")
        second = llm.prompts[-1][0]["content"]
        assert all(word not in second for word in ("钥匙呢", "窗外见", "白色台灯"))


def test_capture_vision_feedback_echoes_revision_but_not_provider_text(tmp_path: Path) -> None:
    app = watch_app(tmp_path)
    service = app.state.watch_service

    async def ingest(update: WatchKeyframeUpdate) -> dict:
        return {"vision_status": "ready", "subtitle_source": "hard", "subtitle_text": "private", "visual_description": ""}

    service.ingest_keyframe = ingest
    point = dict(watch_session_id="watch-1", position_ms=7000, timeline_revision=3)
    with TestClient(app).websocket_connect("/ws/v1/watch/room/watch-1?token=tok") as ws:
        send(ws, "watch.state", **point)
        send(ws, "watch.keyframe", **point, image_base64="ZmFrZQ==")
        feedback = through(ws, "watch.vision")[-1]["payload"]
        assert feedback["timeline_revision"] == 3 and feedback["subtitle_source"] == "hard"
        assert feedback["has_description"] is False and "private" not in str(feedback)


def test_chat_errors_identify_only_the_rejected_or_failed_turn(tmp_path: Path) -> None:
    app = watch_app(tmp_path)

    async def fail(*args, **kwargs):
        raise RuntimeError("private failure")

    app.state.chat_orchestrator.handle_chat_turn = fail
    app.state.watch_service.ingest_keyframe = fail
    with TestClient(app).websocket_connect("/ws/v1/watch/room/watch-1?token=tok") as ws:
        send(ws, "watch.keyframe", "frame-1", watch_session_id="watch-1",
             position_ms=6000, image_base64="ZmFrZQ==")
        watch_error = through(ws, "error")[-1]["payload"]
        assert watch_error["code"] == "watch_failed" and "turn_id" not in watch_error
        for turn, code, options in [
            ("bad-text", "invalid_payload", {"text": " "}),
            ("bad-room", "invalid_watch_session", {"text": "ok", "watch_session_id": "other"}),
            ("bad-speaker", "invalid_target_persona", {"text": "ok", "target_persona_id": "other"}),
            ("x" * 128, "chat_failed", {"text": "ok"}),
        ]:
            send(ws, "chat.send", turn, **options)
            error = through(ws, "error")[-1]["payload"]
            assert error["code"] == code and error.get("turn_id") == turn
            assert "private failure" not in str(error)
        send(ws, "chat.send", "y" * 129, text="ok")
        fallback = through(ws, "error")[-1]["payload"]["turn_id"]
        assert UUID(fallback).version == 4 and str(UUID(fallback)) == fallback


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
            if kind == "chat.send":
                assert error.pop("turn_id") == "event"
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
        assert UUID(fallback).version == 4 and str(UUID(fallback)) == fallback
        assert all(event["payload"].get("turn_id", fallback) == fallback for event in events)
        for blank in ("", "   "):
            send(ws, "chat.send", blank, text="仍保持连接")
            error = through(ws, "error")[-1]["payload"]
            assert error["code"] == "invalid_message"
            assert error["retryable"] is False
        send(ws, "chat.send", "valid-after-blank", text="仍然可用")
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "valid-after-blank"


def test_pc_subtitle_sample_uses_1200ms_and_keeps_single_flight(tmp_path: Path, monkeypatch) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), WatchLLM())
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "本地测试"}, proactive_mode="quiet")["id"]
    entered, release, first_saved, second_saved, third_saved = (Event() for _ in range(5))
    calls: list[int] = []
    positions: list[int] = []

    async def local(width: int, height: int, pixels: bytes) -> str:
        calls.append(len(pixels))
        if len(calls) == 1:
            entered.set()
            await asyncio.to_thread(release.wait, 2)
            return "私密条带文字"
        return "第二条私密文字"

    original = service.remember_ocr

    def capture(session_id: str, position_ms: int, text: str) -> None:
        original(session_id, position_ms, text)
        positions.append(position_ms)
        event = {5000: first_saved, 6200: second_saved, 7400: third_saved}.get(position_ms)
        if event is not None:
            event.set()

    monkeypatch.setattr("app.api.ws_session.read_local_strip", local)
    monkeypatch.setattr(service, "remember_ocr", capture)
    gray8 = "AAAA" * 6826 + "AAA="
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        point = {"watch_session_id": sid, "spoiler_guard": False}
        send(ws, "watch.state", **point, position_ms=5000)
        send(ws, "watch.subtitle_sample", watch_session_id=sid, position_ms=5000, width=320, height=64, gray8=gray8)
        assert entered.wait(2)

        # At 1200ms the sample is due, but the first OCR is still running.
        send(ws, "watch.state", **point, position_ms=6200)
        send(ws, "watch.subtitle_sample", **point, position_ms=6200, width=320, height=64, gray8=gray8)
        send(ws, "test.barrier")
        assert through(ws, "error")[-1]["payload"]["code"] == "unknown_message_type"
        assert not second_saved.is_set()
        release.set()
        assert first_saved.wait(2)
        send(ws, "watch.subtitle_sample", **point, position_ms=6200, width=320, height=64, gray8=gray8)
        assert second_saved.wait(2)

        # Playback-clock spacing is exactly 1200ms; one millisecond earlier is rejected.
        send(ws, "watch.state", **point, position_ms=7399)
        send(ws, "watch.subtitle_sample", **point, position_ms=7399, width=320, height=64, gray8=gray8)
        send(ws, "test.barrier")
        assert through(ws, "error")[-1]["payload"]["code"] == "unknown_message_type"
        assert positions == [5000, 6200]
        send(ws, "watch.state", **point, position_ms=7400)
        send(ws, "watch.subtitle_sample", **point, position_ms=7400, width=320, height=64, gray8=gray8)
        assert third_saved.wait(2)
        assert calls == [320 * 64] * 3
        assert positions == [5000, 6200, 7400]


def test_pc_turn_diagnostics_are_allowlisted_and_ignore_stale_frame(tmp_path: Path, monkeypatch, caplog) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), WatchLLM())
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "PRIVATE_MEDIA"}, proactive_mode="quiet")["id"]
    ocr_saved = Event()
    original_remember = service.remember_ocr

    async def local(width: int, height: int, pixels: bytes) -> str:
        return "PRIVATE_OCR_TEXT"

    def remember(session_id: str, position_ms: int, text: str) -> None:
        original_remember(session_id, position_ms, text)
        ocr_saved.set()

    frame_results = iter((
        {"vision_status": "stale"},
        {"vision_status": "ready", "subtitle_source": "hard", "local_ocr": True,
         "visual_description": "PRIVATE_VISION_TEXT"},
    ))

    async def ingest_frame(update: WatchKeyframeUpdate) -> dict[str, Any]:
        return next(frame_results)

    monkeypatch.setattr("app.api.ws_session.read_local_strip", local)
    monkeypatch.setattr(service, "remember_ocr", remember)
    monkeypatch.setattr(service, "ingest_keyframe", ingest_frame)
    caplog.set_level(logging.INFO, logger="app.api.ws_session")
    gray8 = "AAAA" * 6826 + "AAA="
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        send(ws, "watch.state", watch_session_id=sid, position_ms=5000, spoiler_guard=False)
        send(ws, "watch.subtitle_sample", watch_session_id=sid, position_ms=5000, width=320, height=64, gray8=gray8)
        assert ocr_saved.wait(2)

        send(ws, "watch.state", watch_session_id=sid, position_ms=8000, spoiler_guard=False, user_turn=True)
        send(ws, "watch.subtitle_window", watch_session_id=sid, position_ms=8000,
             cues=[{"start_ms": 7900, "end_ms": 8000, "text": "PRIVATE_WINDOW_TEXT"},
                   {"start_ms": 8001, "end_ms": 8002, "text": "PRIVATE_FUTURE_TEXT"}])
        send(ws, "watch.keyframe", "private-stale-frame-id", watch_session_id=sid, position_ms=8000,
             reason="user_ask", image_base64="PRIVATE_STALE_IMAGE")
        send(ws, "watch.keyframe", "private-good-frame-id", watch_session_id=sid, position_ms=8000,
             reason="user_ask", image_base64="PRIVATE_GOOD_IMAGE")
        send(ws, "chat.send", "private-turn-id", text="PRIVATE_QUESTION_TEXT", use_tools=False)
        events = through(ws, "chat.done")

    assert sum(event["type"] == "watch.vision" for event in events) == 1
    assert "subtitle_received=2" in caplog.text and "subtitle_accepted=1" in caplog.text
    assert all(value in caplog.text for value in (
        "vision_status=ready", "vision_source=hard", "local_ocr=True", "vision_reason=user_ask", "strip_ocr=has_text",
    ))
    assert "PRIVATE_" not in caplog.text


@pytest.mark.parametrize("next_position", [4000, 6000], ids=["rewind", "forward"])
def test_pc_inflight_strip_cannot_enter_question(tmp_path: Path, monkeypatch, caplog, next_position: int) -> None:
    llm = WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    service = app.state.watch_service
    sid = service.create_session(
        "persona-default", "webhtv_pc", {"title": "测试", "media_key": "synthetic"}, proactive_mode="quiet",
    )["id"]
    entered = Event()
    release = asyncio.Event()
    ocr_task = None
    saved = []

    async def local(width: int, height: int, pixels: bytes) -> str:
        nonlocal ocr_task
        ocr_task = asyncio.current_task()
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            # Simulate an OCR provider that returns a late result despite cancellation.
            await release.wait()
        return "旧条带内容"

    async def frame(update: WatchKeyframeUpdate) -> dict:
        release.set()
        assert ocr_task is not None
        await ocr_task
        return {"vision_status": "empty"}

    monkeypatch.setattr("app.api.ws_session.read_local_strip", local)
    monkeypatch.setattr(service, "remember_ocr", lambda *args: saved.append(args))
    monkeypatch.setattr(service, "ingest_keyframe", frame)
    caplog.set_level(logging.INFO, logger="app.api.ws_session")
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        point = {"watch_session_id": sid, "spoiler_guard": False}
        send(ws, "watch.state", **point, position_ms=5000)
        send(ws, "watch.subtitle_sample", **point, position_ms=5000, width=320, height=64, gray8="AAAA" * 6826 + "AAA=")
        assert entered.wait(2)
        send(ws, "watch.state", **point, position_ms=next_position, user_turn=True)
        send(ws, "watch.keyframe", watch_session_id=sid, position_ms=next_position,
             reason="user_ask", image_base64="ZmFrZQ==")
        send(ws, "chat.send", text="现在呢", use_tools=False)
        through(ws, "chat.done")
    assert not saved
    assert "旧条带内容" not in str(llm.prompts)
    assert "strip_ocr=not_requested" in caplog.text


@pytest.mark.parametrize("strip_status, frame_status", [("no_text", "unknown"), ("failed", "stale")])
def test_pc_turn_logs_only_latest_frame_and_fixed_ocr_result(
    tmp_path: Path, monkeypatch, caplog, strip_status: str, frame_status: str,
) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), WatchLLM())
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", {"title": "测试"}, proactive_mode="quiet")["id"]
    strip_done = Event()

    async def local(width: int, height: int, pixels: bytes) -> str:
        asyncio.current_task().add_done_callback(lambda _: strip_done.set())
        if strip_status == "failed":
            raise RuntimeError("PRIVATE_OCR_EXCEPTION")
        return ""

    async def frame(update: WatchKeyframeUpdate) -> dict:
        if update.image_base64 == "FIRST_IMAGE":
            return {"vision_status": "ready", "subtitle_source": "hard", "local_ocr": True}
        return {
            "vision_status": "stale" if frame_status == "stale" else "PRIVATE_STATUS",
            "subtitle_source": "PRIVATE_SOURCE", "local_ocr": "PRIVATE_BOOLEAN",
        }

    monkeypatch.setattr("app.api.ws_session.read_local_strip", local)
    monkeypatch.setattr(service, "ingest_keyframe", frame)
    caplog.set_level(logging.INFO, logger="app.api.ws_session")
    with TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok") as ws:
        point = {"watch_session_id": sid, "position_ms": 5000}
        send(ws, "watch.state", **point, spoiler_guard=False)
        send(ws, "watch.subtitle_sample", **point, width=320, height=64, gray8="AAAA" * 6826 + "AAA=")
        assert strip_done.wait(2)
        send(ws, "watch.state", **point, spoiler_guard=False, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", **point, image_base64="FIRST_IMAGE", reason="user_ask")
        through(ws, "watch.vision")
        send(ws, "watch.keyframe", **point, image_base64="PRIVATE_SECOND_IMAGE", reason="user_ask")
        send(ws, "chat.send", text="现在呢", use_tools=False)
        events = through(ws, "chat.done")
    assert not any(event["type"] == "watch.vision" for event in events)
    messages = [record.getMessage() for record in caplog.records if record.name == "app.api.ws_session"]
    assert len(messages) == 1
    assert "subtitle_received=0 subtitle_accepted=0" in messages[0]
    assert f"vision_status={frame_status} vision_source=none local_ocr=False" in messages[0]
    assert f"vision_reason=user_ask strip_ocr={strip_status}" in messages[0]
    assert "PRIVATE_" not in messages[0]
