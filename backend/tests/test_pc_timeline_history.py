"""PC follow-ups can use played evidence, never a previous frame."""

import pytest

from app.db.database import Database
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.watch.models import WatchStateUpdate, WatchSubtitleWindowUpdate
from app.watch.session import WatchSessionService

MEDIA = {"media_key": "webhtv:test:ep2", "title": "春江", "episode": 2}


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "timeline.db")
    db.initialize()
    return WatchSessionService(db, MemoryStore(db), BondEngine(db))


def room(service, media=MEDIA, client="webhtv_pc"):
    return service.create_session("persona-default", client, media)["id"]


def state(service, sid, at, revision=0, media=None, *, is_playing=True):
    service.update_state(WatchStateUpdate(
        watch_session_id=sid, position_ms=at, timeline_revision=revision, media_ref=media, is_playing=is_playing,
    ))


def window(service, sid, at, *lines, revision=0, start_ms=None):
    return service.ingest_subtitle_window(WatchSubtitleWindowUpdate(
        watch_session_id=sid, position_ms=at, timeline_revision=revision,
        cues=[{"start_ms": end - 500 if start_ms is None else start_ms, "end_ms": end, "text": text}
              for end, text in lines],
    ))


def test_empty_window_is_authoritative_but_earlier_evidence_survives_heartbeats(service):
    sid = room(service)
    state(service, sid, 10_000)
    window(service, sid, 10_000, (9_000, "渡船去南岸"), (10_000, "渡船靠岸了"), (10_001, "渡船又走了"))
    state(service, sid, 10_000)
    window(service, sid, 10_000)
    frame = service.build_watch_context(sid)
    assert not frame.recent_subtitles and "渡船" not in frame.prompt_block
    history = service.buddy_context(sid, "渡船去哪了？")
    assert "历史" in history and "渡船去南岸" in history
    assert "靠岸" not in history and "又走" not in history

    state(service, sid, 14_000)
    window(service, sid, 14_000, (9_000, "渡船去南岸"), (13_000, "小雨停了"))
    state(service, sid, 16_000)
    assert "小雨停了" in service.buddy_context(sid, "刚才说什么？")
    assert not service.build_watch_context(sid).recent_subtitles
    state(service, sid, 200_000)
    history = service.buddy_context(sid, "渡船呢？")
    assert history.count("渡船去南岸") == 1 and "渡船靠岸了" in history
    assert "又走" not in history
    assert service.buddy_context(sid, "太阳系有多大？") == ""


@pytest.mark.parametrize(("at", "revision"), [(9_500, 0), (11_000, 1)])
def test_seek_or_revision_discards_even_still_past_evidence(service, at, revision):
    sid = room(service)
    state(service, sid, 10_000)
    window(service, sid, 10_000, (8_000, "星星落水里"))
    assert "落水里" in service.buddy_context(sid, "星星在哪儿？")
    state(service, sid, at, revision)
    with pytest.raises(ValueError):
        window(service, sid, 10_000, (7_000, "星星旧包"))
    state(service, sid, 15_000, revision)
    assert service.buddy_context(sid, "星星在哪儿？") == ""


def test_only_accepted_packets_in_a_verified_pc_room_feed_history(service):
    for sid in (room(service, client="web_local"), room(service, media={"title": "春江"})):
        state(service, sid, 10_000)
        window(service, sid, 10_000, (9_000, "山风来了"))
        assert service.buddy_context(sid, "山风") == ""

    sid = room(service)
    state(service, sid, 10_000, revision=1)
    for at, revision in ((9_000, 1), (10_000, 0)):
        with pytest.raises(ValueError):
            window(service, sid, at, (8_000, "山风旧包"), revision=revision)
    with pytest.raises(ValueError):
        state(service, sid, 10_000, revision=1, media=dict(MEDIA, episode=3))
    assert window(service, sid, 10_000, (9_000, "山风别集"), revision=1)["accepted_cue_count"] == 0
    state(service, sid, 12_000, revision=1)
    assert service.buddy_context(sid, "山风") == ""


@pytest.mark.asyncio
async def test_history_never_follows_another_room_service_or_ended_watch(service):
    sid, other = room(service), room(service)
    state(service, sid, 10_000)
    window(service, sid, 10_000, (9_000, "纸船顺流而下"))
    state(service, other, 11_000)
    assert service.buddy_context(other, "纸船") == ""
    fresh = WatchSessionService(service.db, service.memory_store, service.bond_engine)
    state(fresh, sid, 11_000)
    assert fresh.buddy_context(sid, "纸船") == ""
    assert "顺流" in service.buddy_context(sid, "纸船")
    state(service, sid, 12_000)
    await service.end_session(sid)
    assert service.buddy_context(sid, "纸船") == ""


def test_late_ocr_requires_an_observed_position_and_never_updates_the_frame(service):
    sid = room(service)
    state(service, sid, 10_000)
    state(service, sid, 12_000)
    service.remember_ocr(sid, 10_000, "石桥见")
    service.remember_ocr(sid, 10_000, " 石桥见 ")
    service.remember_ocr(sid, 11_000, "石桥错位")
    service.remember_ocr(sid, 12_000, "石桥当前")
    service.remember_ocr(sid, 13_000, "石桥未来")
    assert "石桥" not in service.build_watch_context(sid).prompt_block
    assert service.buddy_context(sid, "石桥").count("石桥") == 1
    state(service, sid, 14_000)
    result = service.buddy_context(sid, "石桥")
    assert result.count("石桥见") == 1 and "石桥当前" in result
    assert "[00:10] 硬字幕识别，可能有误：石桥见" in result
    assert "错位" not in result and "未来" not in result
    state(service, sid, 15_000, revision=1)
    service.remember_ocr(sid, 10_000, "石桥旧版")
    assert service.buddy_context(sid, "石桥") == ""


def test_oldest_lines_and_oversized_text_are_bounded(service):
    sid = room(service)
    state(service, sid, 20_000)
    window(service, sid, 20_000, (1_000, "旧灯笼"))
    for start in range(2_000, 2_300, 30):
        window(service, sid, 20_000, *((start + i, f"帆影{start + i}") for i in range(30)))
    window(service, sid, 20_000, (19_000, "新花束" + "红" * 10_000))
    assert service.buddy_context(sid, "旧灯笼") == ""
    block = service.buddy_context(sid, "新花束")
    assert block.splitlines()[1:] == ["[00:19] 新花束" + "红" * 237]
    block = service.buddy_context(sid, "帆影")
    assert "帆影2299" in block and block.count("帆影") == 5


def test_current_subtitle_is_not_history_until_its_latest_boundary_is_past(service):
    sid = room(service)
    for at, playing in ((10_000, True), (12_000, True), (12_000, False), (14_000, True)):
        state(service, sid, at, is_playing=playing)
        window(service, sid, at, (at, "同一句台词"), start_ms=9_000)
        assert service.buddy_context(sid, "同一句台词？") == ""

    state(service, sid, 16_000)
    window(service, sid, 16_000, (15_000, "同一句台词"), start_ms=9_000)
    window(service, sid, 16_000, (12_000, " 同一句台词 "), start_ms=9_000)
    assert service.buddy_context(sid, "同一句台词？").splitlines()[1:] == ["[00:15] 同一句台词"]


def test_same_subtitle_text_at_two_starts_preserves_both_occurrences(service):
    sid = room(service)
    state(service, sid, 10_000)
    window(service, sid, 10_000, (9_000, "同一句台词"), (10_000, "同一句台词"))
    assert service.buddy_context(sid, "同一句台词？").splitlines()[1:] == ["[00:09] 同一句台词"]
    state(service, sid, 11_000)
    assert service.buddy_context(sid, "同一句台词？").splitlines()[1:] == [
        "[00:09] 同一句台词", "[00:10] 同一句台词",
    ]


def test_heartbeat_extension_at_capacity_does_not_evict_earlier_distinct_lines(service):
    sid = room(service)
    state(service, sid, 20_000)
    window(service, sid, 20_000, (1_000, "旧灯笼"))
    for offset in range(0, 254, 30):
        window(service, sid, 20_000, *((2_000 + i, f"帆影{i}") for i in range(offset, min(offset + 30, 254))))
    for at in range(21_000, 25_000, 1_000):
        state(service, sid, at)
        window(service, sid, at, (at, "连贯台词"), start_ms=20_000)
    state(service, sid, 25_000)
    window(service, sid, 25_000, (24_000, "连贯台词"), start_ms=20_000)
    assert "旧灯笼" in service.buddy_context(sid, "旧灯笼")
    window(service, sid, 25_000, (25_000, "新花束"))
    assert service.buddy_context(sid, "旧灯笼") == ""


@pytest.mark.parametrize("ocr_first", [True, False])
def test_text_subtitle_takes_precedence_over_matching_ocr_within_cue(service, ocr_first):
    sid = room(service)
    state(service, sid, 10_000)
    if ocr_first:
        service.remember_ocr(sid, 10_000, "石桥见")
    state(service, sid, 11_000)
    window(service, sid, 11_000, (11_000, "石桥见"), start_ms=9_000)
    if not ocr_first:
        service.remember_ocr(sid, 10_000, "石桥见")
    service.remember_ocr(sid, 11_000, "石桥见")
    assert service.buddy_context(sid, "石桥") == ""
    state(service, sid, 12_000)
    assert service.buddy_context(sid, "石桥").splitlines()[1:] == ["[00:11] 石桥见"]


def test_repeated_point_ocr_without_cue_starts_keeps_only_latest_match(service):
    sid = room(service)
    for at in (10_000, 11_000):
        state(service, sid, at)
        service.remember_ocr(sid, at, "石桥见")
    state(service, sid, 12_000)
    assert service.buddy_context(sid, "石桥").splitlines()[1:] == ["[00:11] 硬字幕识别，可能有误：石桥见"]
