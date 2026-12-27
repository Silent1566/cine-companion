"""Contract tests for PC requests that explicitly ask to read screen text."""

import asyncio
from contextlib import asynccontextmanager, suppress
from unittest.mock import AsyncMock

import pytest

from app.db.database import Database
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.watch.models import WatchKeyframeUpdate, WatchStateUpdate
from app.watch.session import WatchSessionService


BOUND = 3.0
IMAGE = "c3ludGhldGlj"
LOCAL_TEXT = "甲号铭牌"
VISION_TEXT = "乙号铭牌"
SCENE = "蓝色方板"
VISION_RESULT = '{"hard_subtitle":"乙号铭牌","visual_description":"蓝色方板"}'


class ReadingLane:
    def __init__(self, result):
        self.result = result
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.finished = asyncio.Event()

    async def read(self, *_args, **_kwargs):
        self.started.set()
        try:
            await self.release.wait()
            if isinstance(self.result, Exception):
                raise self.result
            return self.result
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        finally:
            self.finished.set()


@pytest.fixture
def pc(tmp_path, monkeypatch):
    def open_room(vision, local, *, configured=True, authorized=True, read_text=True):
        llm = AsyncMock()
        llm.router = None
        llm.configured_slots = {"vision"} if configured else {"chat"}
        llm.complete.side_effect = vision
        ocr = AsyncMock(side_effect=local)
        monkeypatch.setattr("app.watch.vision.read_local_subtitle", ocr)
        db = Database(tmp_path / "screen-text.db")
        db.initialize()
        service = WatchSessionService(db, MemoryStore(db), BondEngine(db), llm_client=llm)
        sid = service.create_session("persona-default", "webhtv_pc", {"title": "测试画面"})["id"]
        point = dict(watch_session_id=sid, position_ms=2000)
        if authorized:
            service.update_state(WatchStateUpdate(**point, is_playing=False))
        frame = WatchKeyframeUpdate(**point, reason="user_ask", image_base64=IMAGE, read_screen_text=read_text)
        return service, frame, llm.complete, ocr

    return open_room


@asynccontextmanager
async def pending_read(service, frame, vision, ocr):
    task = asyncio.create_task(service.ingest_keyframe(frame))
    try:
        await asyncio.wait_for(asyncio.gather(vision.started.wait(), ocr.started.wait()), BOUND)
        yield task
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await asyncio.wait_for(task, BOUND)


def assert_text(result, text, *, local, status="ready"):
    assert result["vision_status"] == status
    assert result["subtitle_source"] == "hard"
    assert result["subtitle_text"] == text
    assert result["local_ocr"] is local


@pytest.mark.asyncio
@pytest.mark.parametrize("winner", ["ocr", "vision"])
async def test_first_screen_text_wins_and_cancels_other_reader(pc, winner):
    vision, ocr = ReadingLane(VISION_RESULT), ReadingLane(LOCAL_TEXT)
    service, frame, _, _ = pc(vision.read, ocr.read)
    async with pending_read(service, frame, vision, ocr) as task:
        first, other = (ocr, vision) if winner == "ocr" else (vision, ocr)
        first.release.set()
        result = await asyncio.wait_for(task, BOUND)
        await asyncio.wait_for(other.cancelled.wait(), BOUND)
    from_ocr = winner == "ocr"
    expected = LOCAL_TEXT if from_ocr else VISION_TEXT
    assert_text(result, expected, local=from_ocr)
    assert result["visual_description"] == ("" if from_ocr else SCENE)
    context = service.build_watch_context(frame.watch_session_id)
    assert [cue.text for cue in context.hard_subtitles] == [expected]
    if from_ocr:
        assert "超时" not in context.prompt_block


@pytest.mark.asyncio
@pytest.mark.parametrize("vision_result", ['{"visual_description":"蓝色方板"}', RuntimeError()], ids=["scene-only", "provider-failure"])
async def test_vision_without_text_leaves_pending_local_reader_running(pc, vision_result):
    vision, ocr = ReadingLane(vision_result), ReadingLane(LOCAL_TEXT)
    service, frame, _, _ = pc(vision.read, ocr.read)
    async with pending_read(service, frame, vision, ocr) as task:
        vision.release.set()
        await asyncio.wait_for(vision.finished.wait(), BOUND)
        # The provider has returned. A scene or failure cannot finish the request
        # while the only possible source of text remains deliberately blocked.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(task), 0.1)
        ocr.release.set()
        assert_text(await asyncio.wait_for(task, BOUND), LOCAL_TEXT, local=True)


@pytest.mark.asyncio
async def test_empty_readers_do_not_invent_text(pc):
    async def empty_vision(*_args, **_kwargs):
        return '{"hard_subtitle":" ","visual_description":""}'

    async def empty_ocr(_image):
        return " "

    service, frame, _, _ = pc(empty_vision, empty_ocr)
    result = await asyncio.wait_for(service.ingest_keyframe(frame), BOUND)
    assert result["subtitle_source"] == "none"
    assert not result["subtitle_text"] and not result["local_ocr"]
    assert not service.build_watch_context(frame.watch_session_id).hard_subtitles


@pytest.mark.asyncio
async def test_cancelling_screen_text_request_cancels_both_readers(pc):
    vision, ocr = ReadingLane(VISION_RESULT), ReadingLane(LOCAL_TEXT)
    service, frame, _, _ = pc(vision.read, ocr.read)
    async with pending_read(service, frame, vision, ocr) as task:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, BOUND)
        await asyncio.wait_for(asyncio.gather(vision.cancelled.wait(), ocr.cancelled.wait()), BOUND)
    assert not service.build_watch_context(frame.watch_session_id).hard_subtitles


async def synthetic_vision(*_args, **_kwargs):
    return VISION_RESULT


async def synthetic_ocr(_image):
    return LOCAL_TEXT


@pytest.mark.asyncio
async def test_screen_text_without_vision_configuration_keeps_local_result_private(pc):
    service, frame, remote, _ = pc(synthetic_vision, synthetic_ocr, configured=False)
    result = await asyncio.wait_for(service.ingest_keyframe(frame), BOUND)
    assert_text(result, LOCAL_TEXT, local=True, status="unavailable")
    assert not result["visual_description"]
    remote.assert_not_called()


@pytest.mark.asyncio
async def test_unauthorized_pc_frame_starts_neither_reader(pc):
    service, frame, remote, ocr = pc(synthetic_vision, synthetic_ocr, authorized=False)
    result = await asyncio.wait_for(service.ingest_keyframe(frame), BOUND)
    assert result["vision_status"] == "stale"
    remote.assert_not_called()
    ocr.assert_not_called()


@pytest.mark.asyncio
async def test_ordinary_pc_question_keeps_vision_first_instead_of_racing(pc):
    service, frame, _, ocr = pc(synthetic_vision, synthetic_ocr, read_text=False)
    result = await asyncio.wait_for(service.ingest_keyframe(frame), BOUND)
    assert_text(result, VISION_TEXT, local=False)
    assert result["visual_description"] == SCENE
    ocr.assert_not_called()


@pytest.mark.asyncio
async def test_only_requested_turn_can_keep_an_alternate_reader(pc):
    from app.watch.vision import TextBackup

    remote = ReadingLane(VISION_RESULT)
    service, frame, _, _ = pc(remote.read, synthetic_ocr)
    backup = TextBackup()
    try:
        result = await asyncio.wait_for(service.ingest_keyframe(frame, backup=backup), BOUND)
        assert_text(result, LOCAL_TEXT, local=True)
        assert remote.started.is_set() and not remote.finished.is_set()
        remote.release.set()
        assert await asyncio.wait_for(backup.extra(), BOUND) == VISION_TEXT
        assert VISION_TEXT not in service.build_watch_context(frame.watch_session_id).prompt_block
    finally:
        backup.close()
    assert not await backup.extra()


@pytest.mark.asyncio
@pytest.mark.parametrize("first,extra,should_add", [
    ("我还不确定。", "海上生明月", True),
    ("我还不确定。", "海上 生明月。", False),
    ("这首诗叫《小山》。", "海上生明月", False),
    ("这首诗的出处暂时认不出来。", "海上生明月", True),
    ("我这边没有暂停处的字幕，你能发一句吗？", "海上生明月", True),
    ("能把原话贴给我吗？我需要几个字才能找出处。", "海上生明月", True),
    ("画面里没找到清晰的原文。", "海上生明月", True),
    ("这里写的是《望月怀远》，作者张九龄。", "海上生明月", False),
    ("这句话出自《劝学》。", "海上生明月", False),
    ("下一站是青松镇。", "海上生明月", False),
    ("我还是不能确定。", "海上生明月", True),
    ("没有这个问题的答案。", "海上生明月", True),
    ("他不是不知道，而是不想告诉你。", "海上生明月", False),
    ("没有，男主没说。", "海上生明月", False),
])
async def test_late_reading_is_only_used_for_new_clues_and_unresolved_answers(first, extra, should_add):
    from app.watch.buddy import BuddyTurn
    from app.watch.models import SubtitleCue, WatchContextSnapshot

    context = WatchContextSnapshot("synthetic", "练习", None, 2000, 6000, False, "quiet")
    if " " in extra:
        context.recent_subtitles.append(SubtitleCue(start_ms=1900, end_ms=2000, text="海上生明月"))
    backup = AsyncMock()
    backup.closed = False
    backup.extra.return_value = extra
    buddy = BuddyTurn(True, "{}", "这是什么诗？", "visual", backup)
    llm = AsyncMock()
    llm.complete.return_value = "这是《望月怀远》中的诗句。"
    addition = await buddy.supplement(llm, context, first)
    assert bool(addition) == should_add
    assert llm.complete.await_count == int(should_add)
    if "小山" in first:
        backup.extra.assert_not_awaited()


def test_private_status_belongs_to_one_turn_and_new_evidence_can_clear_it():
    from app.watch.buddy import BuddyThread, BuddyTurn

    thread = BuddyThread(True, 2000, True)
    need = BuddyTurn(True, "{}", "这是哪一段？", "visual")
    assert need.read_status("[evidence:need] 帮我一下。") == "帮我一下。"
    thread.answered("a", need.subject, need, "帮我一下。")
    assert thread.pending == need.subject
    thread.answered("b", need.subject, need, "帮我一下。\n\n补充：这是第二段。")
    assert not thread.pending
    done = BuddyTurn(True, "{}", "她是谁？", "visual")
    assert done.needs_evidence is None
    assert done.read_status("[emotion:happy|evidence:done] 是小山。") == "[emotion:happy]是小山。"
    assert not done.unresolved("答案已经确定，不用再找。")
    assert done.read_status("[普通书目] 书名") == "[普通书目] 书名"


def test_successful_addition_resolves_pending_question_once():
    from app.watch.buddy import BuddyThread, BuddyTurn

    thread = BuddyThread(True, 2000, True)
    turn = BuddyTurn(True, "{}", "这是什么诗？", "visual")
    answer = "我还不确定。\n\n补充：这是《望月怀远》中的诗句。"
    thread.answered("a", turn.subject, turn, answer)
    assert not thread.pending
    assert list(thread.replies.values()) == [(turn.subject, answer)]
