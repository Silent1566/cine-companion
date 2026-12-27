import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.test_ws_thinking_and_watch import WatchLLM, send, through


FRAME = "c3ludGhldGljLWZyYW1l"
OCR = "列车即将到站"
NEW = "下一站是青松镇"
QUESTION = "快看屏幕，下一站是哪儿？"
UNSURE = "我还不确定。"
EXTRA = "看清了，是青松镇。"
SOLVED = "下一站是松林村。"
SECOND = "这辆车是白色的。"


class RacingLLM(WatchLLM):
    configured_slots = {"chat", "vision"}

    def __init__(self, answer, subtitle):
        super().__init__()
        self.answer = answer
        self.subtitle = subtitle
        self.started = Event()
        self.release = asyncio.Event()
        self.supplements = []

    async def stream(self, slot, messages):
        assert slot == "chat"
        self.prompts.append([dict(m) for m in messages])
        yield self.answer if len(self.prompts) == 1 else SECOND

    async def complete(self, slot, messages, json_mode=False):
        if slot == "vision":
            self.started.set()
            await asyncio.wait_for(self.release.wait(), timeout=6)
            return json.dumps({"hard_subtitle": self.subtitle})
        if slot == "chat":
            self.supplements.append([dict(m) for m in messages])
            assert not json_mode
            return EXTRA
        return await super().complete(slot, messages, json_mode)


@pytest.mark.parametrize("guard", [True, False])
@pytest.mark.parametrize("case", ["new", "duplicate", "answered", "interrupt"])
def test_pc_ocr_stream_only_adds_new_evidence_to_unanswered_turn(tmp_path, monkeypatch, guard, case):
    ocr = AsyncMock(return_value=OCR)
    monkeypatch.setattr("app.watch.vision.read_local_subtitle", ocr)
    answer = SOLVED if case == "answered" else UNSURE
    llm = RacingLLM(answer, OCR if case == "duplicate" else NEW)
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    point = dict(watch_session_id=sid, position_ms=42_000)
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    events = []
    with ThreadPoolExecutor(max_workers=1) as reader, socket as ws:
        def receive(kind):
            events.extend(reader.submit(through, ws, kind).result(timeout=2))
            return events[-1]["payload"]

        def sync():
            send(ws, "watch.state", **point, spoiler_guard=guard, user_turn=True)
            send(ws, "watch.subtitle_window", **point, cues=[])

        sync()
        send(ws, "watch.keyframe", "frame", **point, reason="user_ask", read_screen_text=True, image_base64=FRAME)
        send(ws, "chat.send", "first", text=QUESTION, intent="visual", use_tools=False)
        try:
            assert llm.started.wait(timeout=2)
            assert receive("chat.delta")["delta"] == answer
            ocr.assert_awaited_once_with(FRAME)
            assert OCR in str(llm.prompts[0]) and NEW not in str(llm.prompts[0])
            assert not llm.supplements
            if case == "interrupt":
                send(ws, "audio.interrupt", turn_id="first")
            if case in {"new", "duplicate"}:
                ws.portal.call(llm.release.set)
            # A resolved or interrupted turn must finish while vision is still blocked.
            done = receive("chat.done")
        finally:
            ws.portal.call(llm.release.set)

        assert done["turn_id"] == "first" and done["interrupted"] is (case == "interrupt")
        deltas = [e["payload"] for e in events if e["type"] == "chat.delta"]
        assert all(p["turn_id"] == "first" for p in deltas)
        assert done["full_text"] == "".join(p["delta"] for p in deltas)
        if case == "new":
            assert len(deltas) == 2 and deltas[1]["delta"].count(EXTRA) == 1
            assert len(llm.supplements) == 1
            assert all(t in str(llm.supplements[0]) for t in (QUESTION, UNSURE, NEW))
        else:
            assert done["full_text"] == answer

        if case == "interrupt":
            sync()
            send(ws, "chat.send", "next", text="车身什么颜色？", intent="visual", use_tools=False)
            next_done = receive("chat.done")
            assert next_done["turn_id"] == "next" and next_done["full_text"] == SECOND
            assert NEW not in str(llm.prompts[-1]) and EXTRA not in str(events)
        else:
            history = app.state.memory_store.list_messages("persona-default")
            assert [(m["role"], m["content"]) for m in history] == [
                ("user", QUESTION), ("assistant", done["full_text"]),
            ]

    assert len(llm.prompts) == (2 if case == "interrupt" else 1)
    assert len(llm.supplements) == (1 if case == "new" else 0)
    prompts = llm.prompts + llm.supplements
    assert all(isinstance(m["content"], str) for prompt in prompts for m in prompt)
    history = app.state.memory_store.list_messages("persona-default")
    for marker in (FRAME, "image_url", "image_base64", "data:image/"):
        assert marker not in str((prompts, history, events))


@pytest.mark.parametrize("answer", [UNSURE, SOLVED], ids=["needs-visual", "text-suffices"])
def test_candidate_verse_streams_while_both_readers_are_blocked(tmp_path, monkeypatch, answer):
    line = "水面初平云脚低"
    llm = RacingLLM(answer, NEW)
    ocr_started = Event()

    async def delayed_ocr(_image):
        ocr_started.set()
        await asyncio.wait_for(llm.release.wait(), timeout=6)
        return line  # Adds nothing to the current track.

    monkeypatch.setattr("app.watch.vision.read_local_subtitle", delayed_ocr)
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    point = dict(watch_session_id=sid, position_ms=42_000)
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    events = []
    with ThreadPoolExecutor(max_workers=1) as reader, socket as ws:
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[
            {"start_ms": 41000, "end_ms": 42000, "text": line},
            {"start_ms": 42001, "end_ms": 45000, "text": "future-synthetic"},
        ])
        send(ws, "watch.keyframe", "frame", **point, reason="user_ask", read_screen_text=True, image_base64=FRAME)
        send(ws, "chat.send", "first", text="这是什么诗词？", intent="visual", use_tools=False)
        try:
            assert llm.started.wait(timeout=2) and ocr_started.wait(timeout=2)
            events = reader.submit(through, ws, "chat.delta").result(timeout=2)
            assert events[-1]["payload"]["delta"] == answer
            assert line in str(llm.prompts[0]) and NEW not in str(llm.prompts[0])
            if answer == UNSURE:
                ws.portal.call(llm.release.set)
            done = reader.submit(through, ws, "chat.done").result(timeout=2)[-1]["payload"]
        finally:
            ws.portal.call(llm.release.set)
    assert (EXTRA in done["full_text"]) == (answer == UNSURE)
    assert len(llm.supplements) == int(answer == UNSURE)
    for marker in (FRAME, "image_url", "future-synthetic"):
        assert marker not in str((llm.prompts, llm.supplements))


@pytest.mark.parametrize("tag", ["need", "done", None])
@pytest.mark.parametrize("fresh", [False, True])
def test_uncertain_pc_uses_parallel_backup_before_asking_for_a_screenshot(tmp_path, monkeypatch, tag, fresh):
    class Parallel(RacingLLM):
        def __init__(self):
            missing = (
                "我这边还没看到 13:18 那段的字幕。你发张截图，或者打出诗里的一两句"
                "（记得几个字也行），我帮你认认是哪首诗。"
            )
            super().__init__(SOLVED if tag == "done" else missing, NEW if fresh else OCR)
            self.replied = Event()

        async def stream(self, slot, messages):
            self.prompts.append(messages)
            if tag:
                yield f"[emotion:thinking|evidence:{tag}]"
            yield self.answer[:3]
            yield self.answer[3:]
            self.replied.set()

    llm = Parallel()
    ocr = AsyncMock(return_value=OCR)
    monkeypatch.setattr("app.watch.vision.read_local_subtitle", ocr)
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    point = dict(watch_session_id=sid, position_ms=798_000)
    with socket as ws:
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", "frame", **point, reason="user_ask", read_screen_text=True, image_base64=FRAME)
        send(ws, "chat.send", "turn", text="这首诗是什么", intent="visual", parallel_fallback=True, use_tools=False)
        try:
            assert llm.started.wait(timeout=2) and llm.replied.wait(timeout=2)
            assert OCR in str(llm.prompts[0]) and FRAME not in str(llm.prompts)
            if tag != "done":
                ws.portal.call(llm.release.set)
            events = through(ws, "chat.done")
        finally:
            ws.portal.call(llm.release.set)
    used = tag != "done" and fresh
    expected = EXTRA if used else llm.answer
    assert events[-1]["payload"]["full_text"] == expected
    assert "".join(e["payload"]["delta"] for e in events if e["type"] == "chat.delta") == expected
    assert len(llm.supplements) == int(used) and "evidence:" not in str(events)
    ocr.assert_awaited_once_with(FRAME)


@pytest.mark.parametrize("status,answer,expect_extra", [
    ("need", "请把那里的文字再给我一点。", True),
    ("done", "我看不到他背后的字，但这段确定是《示例》。", False),
])
def test_model_evidence_status_is_private_across_stream_chunks(tmp_path, monkeypatch, status, answer, expect_extra):
    class Marked(RacingLLM):
        async def stream(self, slot, messages):
            self.prompts.append(messages)
            yield "[emotion:thinking|evi"
            yield f"dence:{status}]"
            yield answer

    monkeypatch.setattr("app.watch.vision.read_local_subtitle", AsyncMock(return_value=OCR))
    llm = Marked(answer, NEW)
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    point = dict(watch_session_id=sid, position_ms=42_000)
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", "frame", **point, reason="user_ask", read_screen_text=True, image_base64=FRAME)
        send(ws, "chat.send", "first", text="这是那首诗词的句子", intent="visual", use_tools=False)
        events = through(ws, "chat.delta")
        assert events[-1]["payload"]["delta"] == answer
        ws.portal.call(llm.release.set)
        events.extend(through(ws, "chat.done"))
        assert "evidence:" not in str(events)
        assert "evidence:need" in llm.prompts[0][0]["content"]
        assert events[-1]["payload"]["full_text"] == answer + ("\n\n补充：" + EXTRA if expect_extra else "")
        assert len(llm.supplements) == int(expect_extra)


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("failure", ["vision", "supplement", "interrupt-supplement", "seek"])
def test_late_failures_and_interruptions_do_not_replace_the_streamed_answer(tmp_path, monkeypatch, failure, fallback):
    started = Event()
    stopped = Event()

    class BrokenLane(RacingLLM):
        async def complete(self, slot, messages, json_mode=False):
            if slot == "vision" and failure == "vision":
                await asyncio.wait_for(self.release.wait(), timeout=6)
                raise TimeoutError()
            if slot == "chat":
                if failure == "supplement":
                    raise RuntimeError("synthetic")
                started.set()
                try:
                    await asyncio.wait_for(asyncio.Event().wait(), timeout=6)
                finally:
                    stopped.set()
            return await super().complete(slot, messages, json_mode)

    monkeypatch.setattr("app.watch.vision.read_local_subtitle", AsyncMock(return_value=OCR))
    llm = BrokenLane(UNSURE, NEW)
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", {"title": "练习"}, proactive_mode="quiet",
    )["id"]
    point = dict(watch_session_id=sid, position_ms=42_000)
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "watch.keyframe", "frame", **point, reason="user_ask", read_screen_text=True, image_base64=FRAME)
        send(ws, "chat.send", "first", text=QUESTION, intent="visual", use_tools=False, parallel_fallback=fallback)
        if not fallback:
            assert through(ws, "chat.delta")[-1]["payload"]["delta"] == UNSURE
        ws.portal.call(llm.release.set)
        if failure in {"interrupt-supplement", "seek"}:
            assert started.wait(timeout=2)
            if failure == "seek":
                send(ws, "watch.state", watch_session_id=sid, position_ms=1000, spoiler_guard=True, user_turn=True)
                assert stopped.wait(timeout=2)
                send(ws, "chat.send", "next", text="换个问题", intent="plot", use_tools=False)
                assert through(ws, "chat.done")[-1]["payload"]["full_text"] == SECOND
                return
            send(ws, "audio.interrupt", turn_id="first")
            assert stopped.wait(timeout=2)
        done = through(ws, "chat.done")[-1]["payload"]
        assert done["full_text"] == ("" if fallback and failure == "interrupt-supplement" else UNSURE)
        assert done["interrupted"] is (failure == "interrupt-supplement")
