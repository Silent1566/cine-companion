"""M2/M3 acceptance tests using real SQLite services and an offline REST app."""

from contextlib import closing
from pathlib import Path

import pytest

from app.db.database import Database
from app.watch.models import SubtitleCue


@pytest.mark.parametrize(
    ("subtitle_format", "text"),
    [
        ("srt", "﻿2\r\n00:10:02,000 --> 00:10:04,000\r\n未来秘密\r\n\r\n1\r\n00:00:01,000 --> 00:00:02,500\r\n<i>你好</i>\r\n世界\r\n"),
        ("vtt", "WEBVTT\n\nNOTE not a cue\n秘密不应进入字幕\n\nSTYLE\n::cue { color: red; }\n\nfuture\n10:02.000 --> 10:04.000 align:start\n未来秘密\n\nhello\n00:01.000 --> 00:02.500\n<v 小影><b>你好</b></v>\n世界\n"),
        ("ass", "[Script Info]\nTitle: demo\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:10:02.00,0:10:04.00,Default,,0,0,0,,未来秘密\nComment: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,不能读到\nDialogue: 0,0:00:01.00,0:00:02.50,Default,,0,0,0,,{\\i1}你好{\\i0}\\N世界\n"),
        ("ssa", "[Events]\nFormat: Marked, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: Marked=0,0:00:01.00,0:00:02.50,Default,,0,0,0,,{\\an8}你好\\n世界\nDialogue: Marked=0,0:10:02.00,0:10:04.00,Default,,0,0,0,,未来秘密\n"),
    ],
)
def test_subtitle_parsers_sort_and_strip_formatting(subtitle_format: str, text: str) -> None:
    from app.watch.spoiler_guard import parse_subtitles

    cues = parse_subtitles(text, subtitle_format)
    assert [(cue.start_ms, cue.end_ms, cue.text) for cue in cues] == [
        (1000, 2500, "你好 世界"),
        (602_000, 604_000, "未来秘密"),
    ]


def test_subtitle_parser_skips_malformed_and_empty_cues() -> None:
    from app.watch.spoiler_guard import parse_subtitles

    cues = parse_subtitles("1\nnot a timestamp --> 00:00:01,000\nbad\n\n2\n00:00:04,000 --> 00:00:03,000\nreversed\n\n3\n00:00:02,000 --> 00:00:03,000\n<i></i>\n\n4\n01:02:03,045 --> 01:02:04,500\n鱼 &amp; 猫\n", "srt")
    assert [(cue.start_ms, cue.end_ms, cue.text) for cue in cues] == [
        (3_723_045, 3_724_500, "鱼 & 猫"),
    ]
    with pytest.raises(ValueError):
        parse_subtitles("", "unknown")


def test_spoiler_slice_excludes_future_starts_and_overlong_current_cues() -> None:
    from app.watch.spoiler_guard import slice_subtitles_for_position

    cues = [
        SubtitleCue(start_ms=602_000, end_ms=604_000, text="10:02未来秘密"),
        SubtitleCue(start_ms=590_000, end_ms=591_000, text="刚刚看到的线索"),
        SubtitleCue(start_ms=600_001, end_ms=600_900, text="未来一毫秒也不行"),
        SubtitleCue(start_ms=600_000, end_ms=602_000, text="当前字幕"),
        SubtitleCue(start_ms=599_990, end_ms=602_001, text="结束超限也不行"),
        SubtitleCue(start_ms=400_000, end_ms=405_000, text="过旧字幕"),
        SubtitleCue(start_ms=599_999, end_ms=599_998, text="无效时序"),
    ]
    assert [cue.text for cue in slice_subtitles_for_position(cues, 600_000)] == [
        "刚刚看到的线索", "当前字幕",
    ]


def test_spoiler_slice_limits_to_latest_cues_and_rechecks_after_rewind() -> None:
    from app.watch.spoiler_guard import slice_subtitles_for_position

    cues = [SubtitleCue(start_ms=i * 1000, end_ms=i * 1000 + 500, text=f"字幕{i}") for i in range(45)]
    assert [cue.text for cue in slice_subtitles_for_position(cues, 44_000, max_cues=3)] == [
        "字幕42", "字幕43", "字幕44",
    ]
    assert [cue.text for cue in slice_subtitles_for_position(cues, 1000)] == ["字幕0", "字幕1"]
    assert slice_subtitles_for_position(cues, 44_000, max_cues=0) == []


def test_spoiler_prompt_defensively_filters_raw_subtitles_and_names_episode() -> None:
    from app.watch.spoiler_guard import build_spoiler_prompt

    prompt = build_spoiler_prompt(
        "无名电影", 600_000, episode_label="第2集",
        subtitles=[
            SubtitleCue(start_ms=590_000, end_ms=591_000, text="已见线索"),
            SubtitleCue(start_ms=602_000, end_ms=604_000, text="未来秘密"),
        ],
        visual_notes=["画面里两人在雨中交谈"],
    )
    assert "10:00" in prompt and "600000" in prompt
    assert "无名电影" in prompt and "第2集" in prompt
    assert "已见线索" in prompt and "雨中交谈" in prompt
    assert "未来秘密" not in prompt
    assert "剧透" in prompt and "禁止" in prompt
    assert "01:02:03" in build_spoiler_prompt("长片", 3_723_000)

@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "watch.db")
    database.initialize()
    with closing(database.connect()) as conn, conn:
        conn.executemany(
            "INSERT INTO personas(id, name, speaking_style) VALUES (?, ?, ?)",
            [("persona-b", "风铃", "活泼吐槽"), ("persona-c", "阿衡", "冷静理性")],
        )
    return database


def make_service(db: Database, **kwargs):
    from app.memory.growth import BondEngine
    from app.memory.store import MemoryStore
    from app.watch.session import WatchSessionService

    return WatchSessionService(db, MemoryStore(db), BondEngine(db), **kwargs)


def make_session(service, **kwargs) -> dict:
    options = {
        "persona_id": "persona-default", "client_type": "web_local",
        "media_ref": {"media_key": "test:tv:1", "media_type": "tv", "title": "无名电影", "season": 1, "episode": 2},
    }
    options.update(kwargs)
    return service.create_session(**options)


def add_room_message(db: Database, session_id: str, persona_id: str, content: str, chat_id: str | None = None) -> None:
    import uuid

    with closing(db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO messages(id, persona_id, session_id, watch_session_id, role, content, playback_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), persona_id, chat_id or session_id, session_id, "assistant", content, 600_000),
        )


class RecordingLLM:
    def __init__(self, *, vision: bool = False, fail: bool = False) -> None:
        self.configured_slots = {"chat", "memory"} | ({"vision"} if vision else set())
        self.fail = fail
        self.calls: list[tuple[str, list[dict]]] = []

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        import json

        self.calls.append((slot, messages))
        if self.fail:
            raise RuntimeError("offline")
        if slot == "vision":
            return "两个人在雨中交谈，灯光偏暗。"
        if slot == "memory":
            data = json.loads(messages[-1]["content"])
            return data["persona"]["name"] + "的独立记录：" + "；".join(item["content"] for item in data["messages"])
        return "这句信息量挺大，先接着看～"


def test_create_session_persists_ordered_participants_and_full_subtitles(db: Database) -> None:
    service = make_service(db)
    session = make_session(
        service, persona_ids=["persona-b", "persona-default", "persona-b"],
        subtitles_text="1\n00:09:50,000 --> 00:09:51,000\n已见线索\n\n2\n00:10:00,000 --> 00:10:01,000\n当前对白\n\n3\n00:10:02,000 --> 00:10:04,000\n未来秘密\n", subtitles_format="srt",
    )
    assert [item["persona_id"] for item in session["participants"]] == ["persona-default", "persona-b"]
    assert [item["role_order"] for item in session["participants"]] == [0, 1]
    assert session["subtitle_count"] == 3
    reloaded = make_service(db).get_session(session["id"])
    assert reloaded["participants"] == session["participants"]
    assert reloaded["media_ref"]["title"] == "无名电影"
    assert [item["id"] for item in service.list_sessions(persona_id="persona-b")] == [session["id"]]
    assert service.get_session("missing") is None
    with pytest.raises(ValueError):
        make_session(service, persona_ids=["missing"])
    with pytest.raises(ValueError):
        make_session(service, persona_id="missing")
    assert len(service.list_sessions()) == 1


def test_participant_updates_keep_primary_first_and_validate_before_writing(db: Database) -> None:
    service = make_service(db)
    session = make_session(service, persona_ids=["persona-b"])
    result = service.update_participants(session["id"], ["persona-c", "persona-b", "persona-c"])
    assert [item["persona_id"] for item in result["participants"]] == ["persona-default", "persona-c", "persona-b"]
    with pytest.raises(ValueError):
        service.update_participants(session["id"], ["missing"])
    assert service.get_session(session["id"])["participants"] == result["participants"]
    assert [item["persona_id"] for item in service.update_participants(session["id"], [])["participants"]] == ["persona-default"]


def test_watch_state_keeps_max_monotonic_and_caps_jumps_without_leaking_after_rewind(db: Database) -> None:
    from app.watch.models import WatchStateUpdate

    service = make_service(db)
    sid = make_session(service)["id"]
    normal = service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=10_000, duration_ms=900_000))
    assert normal["duration_watched_ms"] == 10_000
    jumped = service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=900_000, duration_ms=900_000))
    assert 10_000 <= jumped["duration_watched_ms"] <= 25_000
    paused = service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=5000, duration_ms=900_000, is_playing=False))
    assert paused["status"] == "paused" and paused["max_position_ms"] == 900_000
    assert paused["duration_watched_ms"] >= jumped["duration_watched_ms"]
    context = service.build_watch_context(sid)
    assert context.position_ms == 5000 and context.duration_ms == 900_000 and not context.is_playing
    assert make_service(db).get_session(sid)["max_position_ms"] == 900_000
    with pytest.raises(ValueError):
        service.update_state(WatchStateUpdate(watch_session_id="missing", position_ms=0))


def test_full_subtitles_and_live_windows_are_merged_and_strictly_resliced(db: Database) -> None:
    from app.watch.models import WatchStateUpdate, WatchSubtitleWindowUpdate

    service = make_service(db)
    sid = make_session(service, subtitles_text="1\n00:09:50,000 --> 00:09:51,000\n已见线索\n\n2\n00:10:00,000 --> 00:10:01,000\n当前对白\n\n3\n00:10:02,000 --> 00:10:04,000\n未来秘密\n")["id"]
    service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=600_000, duration_ms=900_000))
    update = WatchSubtitleWindowUpdate(watch_session_id=sid, position_ms=600_000, cues=[
        SubtitleCue(start_ms=599_000, end_ms=599_500, text="实时提示"),
        SubtitleCue(start_ms=600_001, end_ms=601_000, text="未来一毫秒"),
        SubtitleCue(start_ms=599_999, end_ms=602_001, text="结束超限"),
    ])
    service.ingest_subtitle_window(update)
    service.ingest_subtitle_window(update)
    context = service.build_watch_context(sid)
    assert [cue.text for cue in context.recent_subtitles] == ["已见线索", "实时提示", "当前对白"]
    assert "未来秘密" not in context.prompt_block and "未来一毫秒" not in context.prompt_block
    assert "结束超限" not in context.prompt_block
    assert "第2集" in context.episode_label
    assert service.build_watch_context(sid, position_ms=589_000).recent_subtitles == []
    assert service.build_watch_context("missing") is None
    persisted_context = make_service(db).build_watch_context(sid, position_ms=600_000)
    assert "未来秘密" not in persisted_context.prompt_block


@pytest.mark.asyncio
async def test_keyframes_use_explicit_vision_slot_dedupe_and_filter_future_notes(db: Database) -> None:
    from app.watch.models import WatchKeyframeUpdate

    llm = RecordingLLM(vision=True)
    service = make_service(db, llm_client=llm)
    sid = make_session(service, persona_ids=["persona-b"])["id"]
    frame = WatchKeyframeUpdate(watch_session_id=sid, position_ms=600_000, image_base64="aW1hZ2U=", frame_hash="hash-a", diff_score=0.8)
    result = await service.ingest_keyframe(frame)
    duplicate = await service.ingest_keyframe(frame)
    assert result["vision_status"] == "ready" and result["status"] == "active"
    assert duplicate["vision_status"] == "duplicate" and duplicate["duplicate"]
    assert len(llm.calls) == 1 and llm.calls[0][0] == "vision"
    instruction = llm.calls[0][1][0]["content"]
    assert "硬字幕" in instruction and "逐字" in instruction and "不猜" in instruction
    image_parts = llm.calls[0][1][-1]["content"]
    assert any(item["type"] == "image_url" and item["image_url"]["url"].startswith("data:image/") for item in image_parts)
    await service.ingest_keyframe(frame.model_copy(update={"reason": "user_ask"}))
    assert len(llm.calls) == 2
    assert any("雨中交谈" in note for note in service.build_watch_context(sid, position_ms=600_000).recent_visual_notes)
    assert make_service(db).build_watch_context(sid, position_ms=599_999).recent_visual_notes == []
    assert any("雨中交谈" in note for note in make_service(db).build_watch_context(sid, position_ms=600_000).recent_visual_notes)
    await service.ingest_keyframe(frame.model_copy(update={"position_ms": 602_000, "frame_hash": "future"}))
    assert all("10:02" not in note for note in service.build_watch_context(sid, position_ms=600_000).recent_visual_notes)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,reason", [
    ("unavailable", "未配置"), ("failed", "失败"), ("timeout", "超时"), ("empty", "空"),
])
async def test_keyframe_markers_explain_missing_vision_without_private_data(db: Database, status: str, reason: str) -> None:
    from unittest.mock import AsyncMock

    from app.watch.models import WatchKeyframeUpdate

    configured = status != "unavailable"
    llm = RecordingLLM(vision=configured)
    error = {"failed": RuntimeError("private detail"), "timeout": TimeoutError("private detail")}.get(status)
    llm.complete = AsyncMock(return_value="  ", side_effect=error)
    service = make_service(db, llm_client=llm)
    sid = make_session(service)["id"]
    result = await service.ingest_keyframe(WatchKeyframeUpdate(watch_session_id=sid, position_ms=1000, image_base64="aW1hZ2U=", frame_hash="private hash"))
    assert result["vision_status"] == status and not result["duplicate"]
    context = service.build_watch_context(sid, position_ms=1000)
    note = context.recent_visual_notes[-1]
    assert "画面" in note and reason in note and "private" not in note and "aW1hZ2U=" not in note
    assert llm.complete.await_count == (1 if configured else 0)


@pytest.mark.asyncio
async def test_proactive_modes_apply_immediately_with_cooldowns_and_round_robin(db: Database) -> None:
    from app.watch.proactive import ProactiveScheduler

    now = [0.0]
    scheduler = ProactiveScheduler(clock=lambda: now[0], balanced_cooldown_s=45, chatty_cooldown_s=18)
    service = make_service(db, scheduler=scheduler)
    sid = make_session(service, persona_ids=["persona-b"], proactive_mode="quiet", subtitles_text="1\n00:09:50,000 --> 00:09:51,000\n已见线索\n\n2\n00:10:00,000 --> 00:10:01,000\n当前对白\n\n3\n00:10:02,000 --> 00:10:04,000\n未来秘密\n")["id"]
    from app.watch.models import WatchStateUpdate

    service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=600_000))
    assert await service.maybe_generate_proactive(sid, diff_score=1.0) == []
    service.set_proactive_mode(sid, "balanced")
    first = await service.maybe_generate_proactive(sid)
    assert len(first) == 1 and first[0].persona_id == "persona-default"
    assert await service.maybe_generate_proactive(sid) == []
    now[0] = 44
    assert await service.maybe_generate_proactive(sid, diff_score=0.3) == []
    now[0] = 45
    second = await service.maybe_generate_proactive(sid, diff_score=0.3)
    assert len(second) == 1 and second[0].persona_id == "persona-b" and second[0].persona_name == "风铃"
    service.set_proactive_mode(sid, "chatty")
    now[0] = 62
    assert await service.maybe_generate_proactive(sid, diff_score=0.8) == []
    now[0] = 63
    third = await service.maybe_generate_proactive(sid, diff_score=0.8)
    assert third[0].persona_id == "persona-default" and third[0].control_suggestion["action"] == "pause"
    service.set_proactive_mode(sid, "quiet")
    now[0] = 200
    assert await service.maybe_generate_proactive(sid, diff_score=1.0) == []
    with closing(db.connect()) as conn:
        speakers = [row[0] for row in conn.execute("SELECT persona_id FROM messages WHERE watch_session_id = ? AND role = ? ORDER BY rowid", (sid, "danmaku"))]
    assert speakers == ["persona-default", "persona-b", "persona-default"]


@pytest.mark.asyncio
async def test_proactive_llm_only_gets_allowed_context_and_own_persona(db: Database) -> None:
    from app.watch.proactive import ProactiveScheduler
    from app.watch.models import WatchStateUpdate

    llm = RecordingLLM(fail=True)
    service = make_service(db, llm_client=llm, scheduler=ProactiveScheduler(llm, balanced_cooldown_s=0, chatty_cooldown_s=0))
    sid = make_session(service, persona_ids=["persona-b"], proactive_mode="chatty", subtitles_text="1\n00:09:50,000 --> 00:09:51,000\n已见线索\n\n2\n00:10:00,000 --> 00:10:01,000\n当前对白\n\n3\n00:10:02,000 --> 00:10:04,000\n未来秘密\n")["id"]
    service.update_state(WatchStateUpdate(watch_session_id=sid, position_ms=600_000))
    first = await service.maybe_generate_proactive(sid, diff_score=0.8)
    second = await service.maybe_generate_proactive(sid, diff_score=0.8)
    assert first[0].persona_id != second[0].persona_id and first[0].text != second[0].text
    assert "未来秘密" not in str(llm.calls)
    with pytest.raises(ValueError):
        await service.maybe_generate_proactive(sid, persona_id="persona-c", diff_score=0.8)


@pytest.mark.asyncio
async def test_watch_end_creates_separate_editable_diaries_and_bond_updates_idempotently(db: Database) -> None:
    service = make_service(db)
    sid = make_session(service, persona_ids=["persona-b"])["id"]
    add_room_message(db, sid, "persona-default", "primary-private")
    add_room_message(db, sid, "persona-b", "secondary-private")
    add_room_message(db, sid, "persona-c", "outsider-private")
    result = await service.end_session(sid, user_rating=8.5, notes="共同感受", duration_watched_ms=120_000)
    assert result["session"]["status"] == "completed" and result["session"]["ended_at"]
    diaries = {diary["persona_id"]: diary for diary in result["diaries"]}
    assert set(diaries) == {"persona-default", "persona-b"}
    assert "primary-private" in str(diaries["persona-default"]) and "secondary-private" not in str(diaries["persona-default"])
    assert "secondary-private" in str(diaries["persona-b"]) and "primary-private" not in str(diaries["persona-b"])
    assert "outsider-private" not in str(diaries)
    assert all(diary["user_rating"] == 8.5 for diary in diaries.values())
    assert {update["persona_id"] for update in result["bond_updates"]} == set(diaries)
    assert all(update["total_watch_minutes"] == 2 and update["completed_titles_count"] == 1 for update in result["bond_updates"])
    repeated = await make_service(db).end_session(sid, duration_watched_ms=999_000)
    assert {item["id"] for item in repeated["diaries"]} == {item["id"] for item in diaries.values()}
    assert repeated["bond_updates"] == []
    edited = service.memory_store.update_diary(diaries["persona-b"]["id"], persona_id="persona-b", summary="手工修订")
    assert edited["summary"] == "手工修订"
    with closing(db.connect()) as conn:
        progress = {row["id"]: (row["total_watch_minutes"], row["completed_titles_count"]) for row in conn.execute("SELECT * FROM personas")}
    assert progress["persona-default"] == (2, 1) and progress["persona-b"] == (2, 1) and progress["persona-c"] == (0, 0)


@pytest.mark.asyncio
async def test_abandoned_watch_gets_diary_without_completed_title_credit(db: Database) -> None:
    service = make_service(db)
    sid = make_session(service)["id"]
    result = await service.end_session(sid, status="abandoned", duration_watched_ms=60_000)
    assert result["diaries"] and result["bond_updates"][0]["completed_titles_count"] == 0
    assert result["bond_updates"][0]["total_watch_minutes"] == 1
    with pytest.raises(ValueError):
        service.update_participants(sid, ["persona-b"])


@pytest.mark.asyncio
async def test_diary_llm_and_best_effort_consolidation_remain_persona_scoped(db: Database) -> None:
    class FailingConsolidator:
        def __init__(self):
            self.calls = []

        async def consolidate_messages(self, persona_id: str, session_id: str) -> dict:
            self.calls.append((persona_id, session_id))
            raise RuntimeError("offline memory provider")

    llm = RecordingLLM()
    consolidator = FailingConsolidator()
    service = make_service(db, llm_client=llm, consolidator=consolidator)
    sid = make_session(service, persona_ids=["persona-b"])["id"]
    add_room_message(db, sid, "persona-default", "only-a", chat_id="chat-a")
    add_room_message(db, sid, "persona-b", "only-b", chat_id="chat-b")
    result = await service.end_session(sid)
    diaries = {item["persona_id"]: item for item in result["diaries"]}
    assert "only-a" in diaries["persona-default"]["summary"] and "only-b" not in diaries["persona-default"]["summary"]
    assert "only-b" in diaries["persona-b"]["summary"] and "only-a" not in diaries["persona-b"]["summary"]
    assert set(consolidator.calls) == {("persona-default", "chat-a"), ("persona-b", "chat-b")}
    memory_calls = [messages for slot, messages in llm.calls if slot == "memory"]
    assert len(memory_calls) == 2
    assert "only-b" not in str(memory_calls[0]) and "only-a" not in str(memory_calls[1])


@pytest.mark.asyncio
async def test_concurrent_watch_end_does_not_double_diaries_or_progress(db: Database) -> None:
    import asyncio

    service = make_service(db)
    sid = make_session(service, persona_ids=["persona-b"])["id"]
    results = await asyncio.gather(service.end_session(sid), service.end_session(sid))
    assert sum(len(item["bond_updates"]) for item in results) == 2
    with closing(db.connect()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM watch_diaries WHERE watch_session_id = ?", (sid,)).fetchone()[0] == 2
        assert conn.execute("SELECT completed_titles_count FROM personas WHERE id = ?", ("persona-b",)).fetchone()[0] == 1


def make_rest_app(service):
    from fastapi import FastAPI
    from app.api.rest_watch import router

    app = FastAPI()
    app.state.watch_service = service
    app.include_router(router)
    return app


def rest_payload(**kwargs) -> dict:
    payload = {
        "persona_id": "persona-default", "persona_ids": ["persona-b"], "client_type": "web_local",
        "media_ref": {"media_key": "test:tv:1", "media_type": "tv", "title": "无名电影", "season": 1, "episode": 2},
    }
    payload.update(kwargs)
    return payload


def test_watch_rest_endpoints_work_offline_and_preview_spoiler_locked_context(db: Database) -> None:
    from fastapi.testclient import TestClient

    service = make_service(db)
    with TestClient(make_rest_app(service)) as client:
        created = client.post("/api/v1/watch/sessions", json=rest_payload(subtitles_text="1\n00:09:50,000 --> 00:09:51,000\n已见线索\n\n2\n00:10:00,000 --> 00:10:01,000\n当前对白\n\n3\n00:10:02,000 --> 00:10:04,000\n未来秘密\n"))
        assert created.status_code == 201
        sid = created.json()["id"]
        assert created.json()["subtitle_count"] == 3 and len(created.json()["participants"]) == 2
        assert client.get("/api/v1/watch/sessions", params={"persona_id": "persona-b", "status": "active", "limit": 1}).json()["sessions"][0]["id"] == sid
        assert client.get(f"/api/v1/watch/sessions/{sid}").json()["id"] == sid
        preview = client.get(f"/api/v1/watch/sessions/{sid}/context", params={"position_ms": 600_000})
        assert preview.status_code == 200 and "未来秘密" not in str(preview.json())
        patched = client.patch(f"/api/v1/watch/sessions/{sid}", json={"proactive_mode": "quiet", "status": "paused", "persona_ids": ["persona-c", "persona-b"]})
        assert patched.status_code == 200 and patched.json()["status"] == "paused" and patched.json()["proactive_mode"] == "quiet"
        assert len(patched.json()["participants"]) == 3
        ended = client.post(f"/api/v1/watch/sessions/{sid}/end", json={"duration_watched_ms": 120_000})
        assert ended.status_code == 200 and len(ended.json()["diaries"]) == 3 and len(ended.json()["bond_updates"]) == 3
        assert client.get(f"/api/v1/watch/sessions/{sid}").json()["status"] == "completed"
        assert client.patch(f"/api/v1/watch/sessions/{sid}", json={"status": "active"}).status_code == 422
        second = client.post("/api/v1/watch/sessions", json=rest_payload()).json()
        closed = client.post(f"/api/v1/watch/sessions/{second['id']}/end")
        assert closed.status_code == 200 and closed.json()["session"]["status"] == "completed"
        assert closed.json()["diaries"][0]["summary"]


@pytest.mark.parametrize("changes,expected", [
    ({"persona_id": "missing"}, 404), ({"persona_ids": ["missing"]}, 404),
    ({"client_type": "bad"}, 422), ({"proactive_mode": "bad"}, 422),
    ({"subtitles_format": "txt"}, 422), ({"persona_ids": [""]}, 422),
    ({"media_ref": []}, 422), ({"media_ref": {"title": 5}}, 422), ({"unexpected": True}, 422),
])
def test_watch_rest_create_validates_payloads_and_missing_personas(db: Database, changes: dict, expected: int) -> None:
    from fastapi.testclient import TestClient

    service = make_service(db)
    with TestClient(make_rest_app(service)) as client:
        assert client.post("/api/v1/watch/sessions", json=rest_payload(**changes)).status_code == expected
        assert client.get("/api/v1/watch/sessions").json() == {"sessions": []}


@pytest.mark.parametrize("path,method,payload", [
    ("/sessions/missing", "get", None), ("/sessions/missing/context", "get", None),
    ("/sessions/missing", "patch", {"proactive_mode": "quiet"}),
    ("/sessions/missing/end", "post", {}),
])
def test_watch_rest_unknown_sessions_return_404(db: Database, path: str, method: str, payload: dict | None) -> None:
    from fastapi.testclient import TestClient

    with TestClient(make_rest_app(make_service(db))) as client:
        response = client.request(method, "/api/v1/watch" + path, **({"json": payload} if payload is not None else {}))
    assert response.status_code == 404


def test_watch_rest_patch_and_end_validation_preserve_existing_session(db: Database) -> None:
    from fastapi.testclient import TestClient

    service = make_service(db)
    sid = make_session(service)["id"]
    with TestClient(make_rest_app(service)) as client:
        for payload in [{"proactive_mode": None}, {"status": "bad"}, {"persona_ids": None}]:
            assert client.patch(f"/api/v1/watch/sessions/{sid}", json=payload).status_code == 422
        assert client.patch(f"/api/v1/watch/sessions/{sid}", json={"persona_ids": ["missing"], "proactive_mode": "quiet"}).status_code == 404
        assert service.get_session(sid)["proactive_mode"] == "balanced"
        for payload in [{"status": "active"}, {"duration_watched_ms": -1}, {"user_rating": 11}, {"notes": None}]:
            assert client.post(f"/api/v1/watch/sessions/{sid}/end", json=payload).status_code == 422
        assert client.get(f"/api/v1/watch/sessions/{sid}/context", params={"position_ms": -1}).status_code == 422
        assert client.get("/api/v1/watch/sessions", params={"status": "invalid"}).status_code == 422
        assert client.get("/api/v1/watch/sessions", params={"persona_id": "missing"}).status_code == 404
        assert service.get_session(sid)["status"] == "active"
