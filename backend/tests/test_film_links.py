"""Synthetic contracts for film evidence and the single-viewer answer path."""

import pytest
from pydantic import ValidationError

from app.cine.film_types import FilmEntry, FilmPoint, Work


def test_film_versions_and_playback_progress_are_unambiguous():
    ref = {"media_key": "webhtv:one", "media_type": "tv", "title": "双岛", "year": 2026, "episode_index": 0}
    p = FilmPoint.from_ref(ref, 5200)
    assert (p.season, p.episode, p.position_ms) == (1, 1, 5200)
    assert FilmPoint.from_ref(dict(ref, year=None), 100) is None
    assert FilmPoint.from_ref(dict(ref, season=None), 5200) == p
    assert FilmPoint.from_ref(dict(ref, episode_index=None), 100) is None
    assert p.work != Work(media_type="tv", title="双岛", year=1999)
    assert FilmPoint.from_ref(dict(ref, episode=5, season=2), 3000).episode == 5
    with pytest.raises(ValidationError):
        FilmEntry(topic="潮汐", text="旧船搁浅", source="合成", episode=2)
    with pytest.raises(ValidationError):
        FilmEntry(topic="潮汐", text="旧船搁浅", source="合成", work=p.work)
    with pytest.raises(ValidationError):
        FilmEntry(topic="潮汐", text="旧船搁浅", source="合成", raw_subtitles=[])


def _application(tmp_path):
    from app.config import Settings
    from app.main import create_app
    from tests.test_ws_thinking_and_watch import WatchLLM

    llm = WatchLLM()
    app = create_app(Settings(data_dir=tmp_path, api_token="tok"), llm)
    return app, llm


WORK = {"media_type": "tv", "title": "双岛", "year": 2026}
MODEL = "qwen3.5:2b"
NOTE = {"work": WORK, "season": 1, "episode": 1, "position_ms": 12000,
        "source": "合成剧本", "topic": "银扣", "text": "银扣由船长交给林安。"}


def test_management_is_authenticated_and_edits_are_live(tmp_path):
    from fastapi.testclient import TestClient
    from unittest.mock import AsyncMock

    app, _ = _application(tmp_path)
    base = "/api/v1/film"
    client = TestClient(app)
    assert client.get(base + "/notes").status_code in (401, 403)
    client.headers["Authorization"] = "Bearer " + app.state.settings.api_token
    app.state.film.local.available = AsyncMock(return_value=[MODEL])
    assert client.get(base + "/local").json() == {"model": "", "available": [MODEL]}
    assert client.put(base + "/local", json={"model": "unsupported"}).status_code == 400
    assert client.put(base + "/local", json={"model": MODEL}).json()["model"] == MODEL
    assert client.put(base + "/local", json={"model": ""}).json()["model"] == ""
    bad = client.post(base + "/import", json={"entries": [NOTE, {**NOTE, "text": "", "unknown": 9}]})
    assert bad.status_code == 422 and client.get(base + "/notes").json()["total"] == 0
    private = client.post(base + "/import", json={"entries": [dict(NOTE, text="合成私密内容\n不能作为资料")]})
    assert private.status_code == 422 and "合成私密内容" not in private.text
    assert client.post(base + "/import", json={"entries": [NOTE]}).json() == {"added": 1}
    row = client.get(base + "/notes", params={"q": "银扣"}).json()["items"][0]
    path = base + "/notes/" + row["id"]
    assert client.patch(path, json={"text": "银扣暂时由船长保管。"}).json()["kind"] == "edited"
    assert client.delete(path).json() == {"deleted": True}
    assert client.get(base + "/notes").json()["total"] == 0


@pytest.mark.parametrize("installed", [True, False])
def test_cross_episode_clue_or_local_answer_delivered_on_real_ws(tmp_path, installed):
    from unittest.mock import AsyncMock
    from fastapi.testclient import TestClient
    from app.cine.film_types import FilmPack
    from tests.test_ws_thinking_and_watch import send, through

    app, llm = _application(tmp_path)
    film = app.state.film
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE),
        FilmEntry(**dict(NOTE, episode=2, position_ms=42001, text="银扣未来内容")),
        FilmEntry(**dict(NOTE, work=dict(WORK, year=1987), text="银扣同名异版"))]))
    if installed:
        film.store.set_model(MODEL)
    film.local.answer = AsyncMock(return_value="船长交给了林安。")
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", dict(WORK, media_key="webhtv:two", season=1, episode=2),
        proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "first", text="银扣交给谁？", intent="plot", use_tools=False)
        events = through(ws, "chat.done")
    assert sum(e["type"] == "chat.done" for e in events) == 1
    if installed:
        assert not llm.prompts and "林安" in events[-1]["payload"]["full_text"]
        evidence = str(film.local.answer.await_args)
    else:
        film.local.answer.assert_not_awaited()
        evidence = str(llm.prompts)
    assert NOTE["text"] in evidence and "合成剧本" in evidence
    assert "同名异版" not in evidence and "未来内容" not in evidence


@pytest.mark.asyncio
async def test_plot_background_yields_to_turn_and_only_keeps_cited_short_clues(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock
    from app.cine.film_types import Extract
    from app.watch.models import SubtitleCue

    app, llm = _application(tmp_path)
    chain = app.state.film
    chain.store.set_model(MODEL)
    started, released = asyncio.Event(), asyncio.Event()

    async def busy(tag, texts):
        assert tag == MODEL and texts == ["林安把信交给船长"]
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            released.set()

    chain.local.digest = busy
    point = FilmPoint(work=WORK, season=1, episode=1, position_ms=13000)
    cues = [SubtitleCue(start_ms=9000, end_ms=12000, text="林安把信交给船长"),
            SubtitleCue(start_ms=13000, end_ms=15000, text="不能看到")]
    chain.observe("room", point, cues)
    await asyncio.wait_for(started.wait(), 2)
    chain.pause("someone-else")
    assert not chain.background.cancelling()
    chain.begin()
    await asyncio.wait_for(released.wait(), 1)
    chain.end()
    assert not chain.store.page("", 0)[0]
    chain.local.digest = AsyncMock(return_value=Extract("林安", "林安交信", "把信交给船长"))
    chain.observe("room", point, cues)
    await chain.background
    row = chain.store.page("", 0)[0][0]
    assert row.kind == "extract" and row.position_ms == 12000 and "把信交给船长" in row.source
    assert not llm.prompts
    chain.store.set_model("")
    chain.observe("room2", point.model_copy(update={"episode": 2}), cues)
    await chain.background
    assert {v.kind for v in chain.store.page("", 0)[0]} == {"clue", "extract"}


@pytest.mark.parametrize("intent,parallel", [("plot", True), ("chat", True), ("plot", False)])
def test_wire_fallback_overrides_shortcut_only_for_this_pc_turn(tmp_path, intent, parallel):
    from fastapi.testclient import TestClient
    from app.cine.film_types import FilmPack
    from tests.test_ws_thinking_and_watch import send, through

    app, llm = _application(tmp_path)
    app.state.film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE)]))
    app.state.film.store.set_model(MODEL)
    started = []

    async def local(tag, question, evidence):
        started.append("local")
        return "林安"

    async def remote(slot, messages):
        started.append("main")
        yield "[emotion:thinking|evidence:need] 还没看到。"

    app.state.film.local.answer = local
    llm.stream = remote
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", dict(WORK, media_key="webhtv:two", season=1, episode=2),
        proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "one", text="银扣交给谁？", intent=intent, parallel_fallback=parallel, use_tools=False)
        events = through(ws, "chat.done")
    assert events[-1]["payload"]["full_text"].startswith("林安")
    assert started.count("local") == 1 and started.count("main") == int(parallel)


@pytest.mark.asyncio
@pytest.mark.parametrize("tagged", [False, True])
async def test_fallback_races_on_a_local_hit_and_need_does_not_win(tmp_path, tagged):
    import asyncio
    from app.cine.film_types import FilmPack
    from app.watch.buddy import BuddyTurn
    from app.watch.models import WatchContextSnapshot

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE)]))
    film.store.set_model(MODEL)
    started = asyncio.Event()
    unfinished = asyncio.Event()

    async def remote():
        started.set()
        if tagged:
            yield "[emotion:thinking|evi"
            yield "dence:need] 还缺线索。"
        else:
            yield "我这边还没"
            yield "看到 13:18 那段的字幕。你发张截图，或者打出诗里的一两句（记得几个字也行），我帮你认认是哪首诗。"
        unfinished.set()

    async def local(tag, question, evidence):
        assert NOTE["text"] in evidence
        await started.wait()
        await unfinished.wait()
        return "林安"

    film.local.answer = local
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
        film_point=FilmPoint.from_ref(dict(WORK, episode=1), 44000))
    turn = BuddyTurn(True, "{}", "银扣给谁？", "plot", parallel_fallback=True)
    async with asyncio.timeout(0.8):
        out = [s async for s in film.reply(context, turn, turn.subject, [], remote)]
    assert out == ["林安（第1季第1集 · 合成剧本）"]


@pytest.mark.asyncio
async def test_parallel_unmarked_reply_flows_once_local_abstains():
    import asyncio
    from contextlib import aclosing
    from app.watch.buddy import BuddyTurn
    from app.watch.film import _first_answer

    first = asyncio.Event()

    async def local():
        await first.wait()
        return ""

    async def main():
        first.set()
        yield "站台"
        await asyncio.Event().wait()

    buddy = BuddyTurn(True, "{}", "什么地方？", "visual", parallel_fallback=True)
    async with asyncio.timeout(1), aclosing(_first_answer(local, main, True, buddy)) as stream:
        assert await anext(stream) == "站台"


@pytest.mark.asyncio
async def test_need_status_releases_original_stream_when_local_abstains():
    from app.watch.film import _first_answer

    async def remote():
        yield "[emotion:thinking|evidence:need] 缺"
        yield "少证据"

    async def abstain():
        return ""

    result = [s async for s in _first_answer(abstain, remote, True)]
    assert "".join(result) == "[emotion:thinking|evidence:need] 缺少证据"


@pytest.mark.asyncio
async def test_complex_turn_runs_concurrently_and_cancels_the_slower_lane(tmp_path):
    import asyncio
    from app.watch.buddy import BuddyTurn
    from app.watch.models import WatchContextSnapshot, SubtitleCue

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.set_model(MODEL)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def remote():
        started.set()
        try:
            await asyncio.Event().wait()
            yield "迟来的推测"
        finally:
            stopped.set()

    async def local(tag, question, evidence):
        await started.wait()
        return "他可能在保护船长。"

    film.local.answer = local
    q = "他为什么改口？"
    context = WatchContextSnapshot("room", "合成", None, 14000, 90000, False, "quiet",
        recent_subtitles=[SubtitleCue(start_ms=13000, end_ms=14000, text="不是船长拿的")])
    turn = BuddyTurn(True, "{}", q, "plot")
    async with asyncio.timeout(2):
        out = [s async for s in film.reply(context, turn, q, [], remote)]
    assert out == ["他可能在保护船长。"] and stopped.is_set()


@pytest.mark.asyncio
async def test_metadata_fills_only_misses_without_disclosing_the_question(tmp_path):
    import httpx
    from app.cine.film_sources import metadata
    from app.llm.router import SlotConfig
    from app.schemas.common import MediaRef

    app, _ = _application(tmp_path)
    catalog = app.state.cine_catalog
    point = FilmPoint.from_ref(dict(WORK, tmdb_id=781, episode=1), 52000)
    seen = []

    def respond(req):
        seen.append(req)
        return httpx.Response(200, json={"cast": [{"name": "演示甲", "character": "船长"}],
                                        "spoilers": "不应使用此处", "crew": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as fake:
        catalog.tmdb.http_client = catalog.douban.http_client = fake
        assert not await metadata(catalog, point, "船长是谁演的？")
        assert not seen
        app.state.model_router.upsert_slot(SlotConfig(slot="tmdb", provider="tmdb", api_key="synthetic"))
        rows = await metadata(catalog, point, "船长是谁演的？")
        assert "演示甲" in str(rows) and "不应使用" not in str(rows)
        assert len(seen) == 1 and seen[0].url.path.endswith("/tv/781/credits")
        assert set(seen[0].url.params.keys()) <= {"api_key", "language"}
        catalog.upsert_media_status(MediaRef(**WORK, tmdb_id=781, media_key="demo:781"), "watching", {"tmdb": 7.8})
        rows = await metadata(catalog, point, "评分是多少？")
        assert "7.8" in str(rows) and len(seen) == 1
        assert not await metadata(catalog, point, "他为什么不回家？")
        assert len(seen) == 1


@pytest.mark.asyncio
async def test_main_tag_alone_cannot_win_and_failed_local_never_blocks_stream():
    import asyncio
    from app.watch.film import _first_answer

    prefix = asyncio.Event()

    async def main():
        prefix.set()
        yield "[emotion:happy]"
        await asyncio.Event().wait()

    async def ready():
        await prefix.wait()
        # Give a tag-only stream time to reach the consumer before a real word.
        await asyncio.sleep(0.03)
        return "先到的文字"

    async def abstain():
        return ""

    async def useful():
        yield "[emotion:"
        yield "happy]"
        yield "先到"
        yield "的文字"

    async with asyncio.timeout(1):
        assert [part async for part in _first_answer(ready, main, True)] == ["先到的文字"]
        assert "".join([s async for s in _first_answer(abstain, useful, True)]) == "[emotion:happy]先到的文字"


def test_playback_windows_do_not_persist_out_of_window_or_viewer_text(tmp_path):
    import asyncio
    from threading import Event
    from fastapi.testclient import TestClient
    from tests.test_ws_thinking_and_watch import send, through

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.set_model(MODEL)
    busy, released = Event(), Event()
    batch = []

    async def digest(tag, lines):
        batch.extend(lines)
        busy.set()
        try:
            await asyncio.Event().wait()
        finally:
            released.set()

    film.local.digest = digest
    ref = dict(WORK, episode=1, media_key="webhtv:demo")
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", ref, proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=190000)
        send(ws, "watch.state", **point, spoiler_guard=False, is_playing=True,
             matched_danmaku={"media_key": ref["media_key"], "items": [{"at_ms": 190000, "text": "匿名观众"}]})
        send(ws, "watch.subtitle_window", **point, cues=[
            {"start_ms": 10, "end_ms": 500, "text": "过期的线索"},
            {"start_ms": 185000, "end_ms": 189000, "text": "水闸升起了"},
            {"start_ms": 191000, "end_ms": 192000, "text": "下一幕的线索"},
        ])
        try:
            assert busy.wait(2)
            assert batch == ["水闸升起了"]
        finally:
            send(ws, "watch.state", **point, spoiler_guard=False, user_turn=True)
            assert released.wait(2)
        send(ws, "chat.send", "first", text="刚才谁在说话", intent="chat", use_tools=False)
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "first"
    assert not film.store.page("", 0)[0]


@pytest.mark.asyncio
async def test_general_culture_search_uses_current_dialogue_even_with_old_plot_notes(tmp_path):
    from app.cine.film_types import FilmPack
    from app.watch.buddy import BuddyTurn
    from app.watch.models import WatchContextSnapshot, SubtitleCue

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE),
        FilmEntry(topic="旗语", text="航海中用旗帜传递信号。", source="合成航海词典")]))
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
        recent_subtitles=[SubtitleCue(start_ms=42000, end_ms=44000, text="快打旗语")],
        film_point=FilmPoint.from_ref(dict(WORK, episode=1), 44000))
    q = "他这句是什么意思？"
    messages = [{"role": "user", "content": q}]

    async def main():
        yield "OK"

    async for _ in film.reply(context, BuddyTurn(True, "{}", q, "plot"), q, messages, main):
        pass
    assert "合成航海词典" in str(messages)
    assert "银扣" not in str(messages)


def test_starter_is_importable_and_packaged(tmp_path):
    from pathlib import Path
    import runpy
    from app.cine.film_types import FilmPack

    root = Path(__file__).resolve().parents[2]
    name = "docs/integration/film-starter.json"
    pack = FilmPack.model_validate_json((root / name).read_bytes())
    app, _ = _application(tmp_path)
    store = app.state.film.store
    assert store.import_pack(pack) == len(pack.entries)
    assert store.import_pack(pack) == 0
    assert any(n.topic == "长镜头" for n in store.search(None, "为什么这里用长镜头？"))
    assert any(n.topic == "青鸟" for n in store.search(None, "青鸟在说什么"))
    assert name in runpy.run_path(str(root / "scripts/build_windows_release.py"))["RUNTIME_FILES"]


@pytest.mark.asyncio
@pytest.mark.parametrize("allow", [True, False])
async def test_local_follow_up_grounds_only_in_evidence_not_an_earlier_question(tmp_path, allow):
    import httpx
    import json
    from app.cine.film_types import FilmPack
    from app.local_ai.film import FilmLocal
    from app.watch.buddy import BuddyTurn
    from app.watch.models import WatchContextSnapshot

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.set_model(MODEL)
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE)]))
    seen = []

    def respond(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        body = json.loads(json.loads(req.content)["messages"][1]["content"])
        seen.append(body)
        answer = "林安" if allow else "副官"
        result = {"supported": True, "answer": answer, "quote": answer}
        return httpx.Response(200, json={"model": MODEL, "done": True,
            "message": {"role": "assistant", "content": json.dumps(result)}})

    film.local = FilmLocal(transport=httpx.MockTransport(respond))
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
        film_point=FilmPoint.from_ref(dict(WORK, episode=2), 44000))
    turn = BuddyTurn(True, "{}", "那枚银扣在副官手上？", "follow")

    async def main():
        yield "主模型核对"

    out = [x async for x in film.reply(context, turn, "到底是谁？", [], main)]
    assert seen and "副官" not in seen[0]["evidence"]
    assert "银扣" in seen[0]["question"] and "到底是谁" in seen[0]["question"]
    assert out == (["林安（第1季第1集 · 合成剧本）"] if allow else ["主模型核对"])


def test_multiplayer_pc_never_indexes_private_evidence_even_for_one_addressee(tmp_path):
    from unittest.mock import Mock
    from fastapi.testclient import TestClient
    from app.cine.film_types import FilmPack
    from tests.test_ws_thinking_and_watch import send, through

    app, llm = _application(tmp_path)
    film = app.state.film
    film.observe = Mock()
    film.pause = Mock()
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE)]))
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", dict(WORK, media_key="webhtv:two", season=1, episode=2),
        persona_ids=["persona-male"], proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=True, is_playing=True)
        send(ws, "watch.typing", watch_session_id=sid, typing=True)
        send(ws, "watch.typing", watch_session_id=sid, typing=False)
        send(ws, "watch.subtitle_window", **point, cues=[
            {"start_ms": 41000, "end_ms": 42000, "text": "大家都来了"},
        ])
        send(ws, "chat.send", "first", text="银扣交给谁？", intent="plot", use_tools=False,
             target_persona_id="persona-default")
        assert through(ws, "chat.done")[-1]["payload"]["turn_id"] == "first"
    assert llm.prompts and NOTE["text"] not in str(llm.prompts)
    film.observe.assert_not_called()
    film.pause.assert_not_called()


@pytest.mark.asyncio
async def test_future_question_never_shortcircuits_with_an_old_fact(tmp_path):
    from unittest.mock import AsyncMock
    from app.cine.film_types import FilmPack
    from app.watch.buddy import BuddyTurn
    from app.watch.models import WatchContextSnapshot

    app, _ = _application(tmp_path)
    film = app.state.film
    film.store.import_pack(FilmPack(entries=[FilmEntry(**NOTE)]))
    film.store.set_model(MODEL)
    film.local.answer = AsyncMock(return_value="林安")
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
        film_point=FilmPoint.from_ref(dict(WORK, episode=1), 44000))
    q = "银扣最后落在谁手里？"

    async def main():
        yield "按提问范围回答"

    for guard in (False, True):
        turn = BuddyTurn(guard, "{}", q, "plot")
        assert [x async for x in film.reply(context, turn, q, [], main)] == ["按提问范围回答"]
    film.local.answer.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_a_version_matched_title_goes_to_explicitly_enabled_search(tmp_path):
    import httpx
    from app.cine.film_sources import metadata
    from app.llm.router import SlotConfig

    app, _ = _application(tmp_path)
    catalog = app.state.cine_catalog
    point = FilmPoint.from_ref(dict(WORK, episode=3), 126000)
    sent = []

    def respond(req):
        sent.append(req)
        return httpx.Response(200, json={"results": [
            {"id": 81, "name": WORK["title"], "vote_average": 7.8, "first_air_date": "2009-01-01"},
            {"id": 82, "name": WORK["title"], "vote_average": 8.4, "first_air_date": "2026-01-01"},
        ]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as fake:
        catalog.tmdb.http_client = catalog.douban.http_client = fake
        for enabled in (False, True):
            app.state.model_router.upsert_slot(SlotConfig(slot="tmdb", provider="tmdb",
                api_key="synthetic", options={"enabled": enabled}))
            value = await metadata(catalog, point, "刚才那段录音里提到的本剧评分呢？")
            if not enabled:
                assert value == {} and not sent
        assert value == {"tmdb": {"评分": {"tmdb": 8.4}}}
        assert len(sent) == 1 and sent[0].method == "GET" and not sent[0].content
        assert sent[0].url.path.endswith("/search/tv")
        assert set(sent[0].url.params) == {"query", "api_key"}
        assert sent[0].url.params["query"] == WORK["title"]
