"""Offline turn timings. No real playback, account or configured gateway."""

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cine.film_types import FilmEntry, FilmPack, FilmPoint
from app.llm.router import SlotConfig
from app.watch.buddy import BuddyTurn
from app.watch.models import WatchContextSnapshot
from tests.test_film_links import MODEL, NOTE, WORK, _application
from tests.test_ws_thinking_and_watch import send, through


REF = dict(WORK, tmdb_id=781, episode=2, season=1, media_key="webhtv:two")
DETAILS = dict(media_type="tv", tmdb_id=781, year=2026, cast=[
    {"name": "林安", "role": "青竹"}, {"name": "韩舒", "role": "小满"}], directors=["秦和"])
QUESTION = "这部剧的女主是谁"


def ask(app, text, details=None, *, intent="metadata"):
    sid = app.state.watch_service.create_session(
        "persona-default", "webhtv_pc", REF, proactive_mode="quiet",
    )["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=False, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "one", text=text, intent=intent, film_details=details, use_tools=False)
        events = through(ws, "chat.done")
        done = events[-1]["payload"]
        assert done["full_text"] == "".join(e["payload"]["delta"] for e in events if e["type"] == "chat.delta")
        return events, done


@pytest.mark.parametrize("query,expected", [("青竹是谁演的？", "林安"), ("导演是谁？", "秦和"),
                                           ("这部剧的演员有哪些？", "韩舒")])
def test_player_direct_never_waits_for_generation(tmp_path, query, expected):
    app, llm = _application(tmp_path)
    _, done = ask(app, query, DETAILS)
    assert expected in done["full_text"] and not llm.prompts
    timing = done["film_timing"]
    assert timing["main_ms"] == -1 and timing["source"] == "player"
    assert 0 <= timing["lookup_ms"] <= timing["first_ms"] <= timing["total_ms"]
    assert timing["main_first_ms"] == -1
    assert "林安" not in str(timing) and not timing["fallback"]


def test_same_work_cited_lead_beats_unrelated_notes_and_billing_order(tmp_path):
    app, llm = _application(tmp_path)
    notes = [FilmEntry(**dict(NOTE, work=dict(WORK, tmdb_id=781), topic="女主角", text="韩舒")),
             FilmEntry(**dict(NOTE, topic="女主角", text="未来名字", episode=3)),
             FilmEntry(**dict(NOTE, topic="女主角", text="旧版名字", work=dict(WORK, year=2003)))]
    app.state.film.store.import_pack(FilmPack(entries=notes))
    _, done = ask(app, QUESTION, DETAILS)
    assert "韩舒" in done["full_text"] and "合成剧本" in done["full_text"] and not llm.prompts
    assert done["film_timing"]["source"] == "notes"


@pytest.mark.parametrize("override", [{"tmdb_id": 780}, {"year": 2024}, {"media_type": "movie"}])
def test_player_version_mismatch_never_reaches_main(tmp_path, override):
    app, llm = _application(tmp_path)
    _, done = ask(app, QUESTION, dict(DETAILS, **override))
    assert llm.prompts and "韩舒" not in str(llm.prompts)
    assert done["film_timing"]["main_ms"] >= 0 and done["film_timing"]["source"] == "main"


def test_five_seconds_without_evidence_keeps_the_useful_late_answer(tmp_path, monkeypatch):
    app, llm = _application(tmp_path)
    monkeypatch.setattr("app.watch.film.FIRST_EVIDENCE_SECONDS", 0.03)
    gate = asyncio.Event()

    async def remote(slot, messages):
        yield "[emotion:thinking|evidence:done]"
        await asyncio.wait_for(gate.wait(), 2)
        yield "女主角由韩舒饰演。"

    llm.stream = remote
    sid = app.state.watch_service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=False, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "first", text=QUESTION, intent="metadata", use_tools=False)
        events = []
        for _ in range(3):
            events.extend(through(ws, "chat.status"))
            if events[-1]["payload"]["stage"] == "film_wait":
                break
        assert events[-1]["payload"]["stage"] == "film_wait"
        assert not any(e["type"] == "chat.delta" for e in events)
        ws.portal.call(gate.set)
        events.extend(through(ws, "chat.done"))
        assert events[-1]["payload"]["full_text"] == "女主角由韩舒饰演。"
        timing = events[-1]["payload"]["film_timing"]
        assert timing["fallback"] and timing["first_ms"] >= max(30, timing["main_ms"])
        assert timing["main_ms"] <= timing["main_first_ms"] <= timing["first_ms"]


@pytest.mark.asyncio
async def test_billing_is_partial_only_and_main_is_not_cancelled(tmp_path, monkeypatch):
    app, _ = _application(tmp_path)
    monkeypatch.setattr("app.watch.film.FIRST_EVIDENCE_SECONDS", 0.03)
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
                                  film_point=FilmPoint.from_ref(REF, 44000))
    from app.cine.film_types import FilmDetails
    buddy = BuddyTurn(False, "{}", QUESTION, "metadata", details=FilmDetails(**DETAILS))
    messages = [{"role": "user", "content": QUESTION}]
    gate = asyncio.Event()

    async def main():
        assert "韩舒" in str(messages)
        yield "[emotion:thinking|evidence:done]"
        await gate.wait()
        yield "是韩舒。"

    async with asyncio.timeout(2):
        stream = app.state.film.reply(context, buddy, QUESTION, messages, main)
        first = await anext(stream)
        assert "林安" in first and "韩舒" in first and "未标明" in first
        gate.set()
        rest = "".join([chunk async for chunk in stream])
        assert "是韩舒" in rest and "evidence" not in rest and buddy.timing.fallback


@pytest.mark.asyncio
async def test_use_enabled_credits_once_and_never_after_revocation(tmp_path):
    app, _ = _application(tmp_path)
    from app.cine.film_sources import metadata
    cat = app.state.cine_catalog
    requests = []

    def response(req):
        requests.append(req)
        return httpx.Response(200, json={"cast": [{"name": "林安", "character": "青竹"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as fake:
        cat.tmdb.http_client = fake
        for enabled in (True, True, False):
            app.state.model_router.upsert_slot(SlotConfig(slot="tmdb", provider="tmdb", api_key="fixture",
                                                        options={"enabled": enabled}))
            facts = await metadata(cat, FilmPoint.from_ref(REF, 42000), QUESTION)
            assert ("林安" in str(facts)) is enabled
        assert len(requests) == 1 and requests[0].url.path.endswith("/tv/781/credits")
        assert not requests[0].content and QUESTION not in str(requests[0].url)


@pytest.mark.parametrize("invalid", [{"cast": [{"name": "ht" + "tps://example.invalid"}]},
                                      {"cast": [{"name": "[emotion:happy]"}]}, {"extra": "no"}])
def test_invalid_optional_details_are_not_forwarded(tmp_path, invalid):
    app, llm = _application(tmp_path)
    _, done = ask(app, "导演是谁？", dict(DETAILS, **invalid))
    assert llm.prompts and "秦和" not in str(llm.prompts)
    assert done["film_timing"]["source"] == "main"


@pytest.mark.asyncio
async def test_slow_model_cancelled_on_interrupt_and_tag_never_leaks(tmp_path, monkeypatch):
    app, _ = _application(tmp_path)
    from app.cine.film_types import FilmDetails
    monkeypatch.setattr("app.watch.film.FIRST_EVIDENCE_SECONDS", 0.03)
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
                                  film_point=FilmPoint.from_ref(REF, 44000))
    turn = BuddyTurn(False, "{}", QUESTION, "metadata", details=FilmDetails(**DETAILS))
    stopped = asyncio.Event()

    async def main():
        try:
            yield "[emotion:think"
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with asyncio.timeout(1):
        stream = app.state.film.reply(context, turn, QUESTION, [], main)
        assert "未标明" in await anext(stream)
        await stream.aclose()
        assert stopped.is_set()


@pytest.mark.asyncio
async def test_authoritative_answers_require_the_right_field_and_version(tmp_path):
    from app.cine.film_types import FilmDetails
    from app.cine.film_sources import metadata, answer_for
    app, _ = _application(tmp_path)
    point = FilmPoint.from_ref(REF, 42000)
    details = FilmDetails(**DETAILS, rating=8.4, writers=["陈远"])
    for field, expected in (("year", "2026"), ("rating", "8.4"), ("writer", "陈远")):
        facts = await metadata(app.state.cine_catalog, point, "", field=field, details=details)
        answer, partial = answer_for(facts, field, "")
        assert expected in answer and not partial
    facts = await metadata(app.state.cine_catalog, point, QUESTION, field="female_lead", details=details, guard=True)
    assert "青竹" not in str(facts)
    assert not answer_for(facts, "female_lead", QUESTION)[0]


def test_fast_credits_do_not_guess_a_lead_or_wait_for_weak_answer(tmp_path):
    app, llm = _application(tmp_path)
    app.state.film.store.set_model(MODEL)
    app.state.film.local.answer = AsyncMock(return_value="林安")

    async def remote(slot, messages):
        assert "韩舒" in str(messages)
        yield "[emotion:neutral|evidence:done] 是韩舒。"

    llm.stream = remote
    _, done = ask(app, QUESTION, DETAILS)
    assert done["full_text"] == "是韩舒。"
    assert not done["film_timing"]["fallback"]
    app.state.film.local.answer.assert_not_awaited()


def test_simple_metadata_keeps_version_not_irrelevant_dialogue(tmp_path):
    app, llm = _application(tmp_path)
    _, result = ask(app, QUESTION, DETAILS)
    assert llm.prompts and result["full_text"]
    prompt = str(llm.prompts[0])
    assert "双岛" in prompt and "2026" in prompt and "韩舒" in prompt
    assert "最近对话" not in prompt and "已播历史" not in prompt and "本次指向" not in prompt


def test_no_implicit_lead_from_order_and_no_role_mix_up():
    from app.cine.film_sources import answer_for
    cast = {"播放器资料": {"演员": [{"name": "林安", "role": "青竹"}, {"name": "秋霞", "role": "青竹"}]}}
    assert not answer_for(cast, "role", "青竹是谁演的？")[0]
    assert not answer_for(cast, "female_lead", QUESTION)[0]
    assert not answer_for(cast, "male_lead", "男主角是谁")[0]


@pytest.mark.parametrize("field,role", [("female_lead", "女主角"), ("male_lead", "男主角")])
def test_labelled_lead_beats_billing_and_conflicts_abstain(field, role):
    from app.cine.film_sources import answer_for
    cast = [{"name": "甲", "role": "小满"}, {"name": "乙", "role": role}]
    facts = {"播放器资料": {"演员": cast}}
    result, partial = answer_for(facts, field, "")
    assert "乙" in result and "甲" not in result and not partial
    cast.append({"name": "丙", "role": role})
    assert not answer_for(facts, field, "")[0]


@pytest.mark.asyncio
async def test_quick_need_status_prefers_the_verified_partial():
    from app.watch.film import _first_answer

    async def main():
        yield "[emotion:thinking|evidence:need] 我没看到字幕。"

    turn = BuddyTurn(False, "{}", QUESTION, "metadata")
    first = "资料列出演员林安、韩舒，未标明谁是女主角。"
    result = [s async for s in _first_answer(AsyncMock(return_value=""), main, True, turn, first)]
    assert result == [first] and turn.timing.fallback


@pytest.mark.asyncio
async def test_parallel_local_with_usable_note_not_held_by_head_start(tmp_path):
    app, _ = _application(tmp_path)
    context = WatchContextSnapshot("room", "双岛", None, 44000, 90000, False, "quiet",
                                  film_point=FilmPoint.from_ref(REF, 44000))
    film = app.state.film
    film.store.set_model(MODEL)
    film.store.import_pack(FilmPack(entries=[FilmEntry(**dict(NOTE, topic="导演", text="导演由秦和、钱伊联合担任。"))]))
    started, stopped = asyncio.Event(), asyncio.Event()

    async def main():
        started.set()
        try:
            await asyncio.Event().wait()
            yield "太迟了"
        finally:
            stopped.set()

    async def answer(tag, question, evidence):
        await started.wait()
        assert "秦和" in evidence
        return "秦和、钱伊"

    film.local.answer = answer
    question = "导演是谁？"
    turn = BuddyTurn(False, "{}", question, "metadata")
    async with asyncio.timeout(0.65):
        output = "".join([c async for c in film.reply(context, turn, question, [], main)])
    assert "秦和、钱伊" in output and started.is_set() and stopped.is_set()
    assert turn.timing.source == "local" and turn.timing.main_ms >= 0


@pytest.mark.asyncio
async def test_scoped_crew_metadata_and_cache_not_reused_after_source_change(tmp_path):
    from app.cine.film_sources import metadata, answer_for
    app, _ = _application(tmp_path)
    point = FilmPoint.from_ref(REF, 42000)
    requests = []

    def serve(req):
        requests.append(req.url.host)
        return httpx.Response(200, json={"crew": [
            {"job": "Director", "name": "陈石"}, {"job": "Writer", "name": "秋泉"},
            {"job": "Director", "name": "[emotion:neutral]"}], "cast": [], "overview": "无关剧情"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as fake:
        app.state.cine_catalog.tmdb.http_client = fake
        for i in (1, 1, 2):
            app.state.model_router.upsert_slot(SlotConfig(slot="tmdb", provider="tmdb", api_key="fixture",
                                                        base_url=f"https://provider{i}.invalid/3"))
            facts = await metadata(app.state.cine_catalog, point, "", field="director")
            assert "无关剧情" not in str(facts) and "emotion" not in str(facts)
            answer, partial = answer_for(facts, "director", "")
            assert "陈石" in answer and "秋泉" not in answer and not partial
    assert requests == ["provider1.invalid", "provider2.invalid"]


def test_explicitly_quoted_question_keeps_prior_material(tmp_path):
    app, llm = _application(tmp_path)
    sid = app.state.watch_service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        for index, text in enumerate(("你了解另一版的故事吗？", QUESTION)):
            send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
            send(ws, "watch.subtitle_window", **point, cues=[])
            send(ws, "chat.send", f"q{index}", text=text, intent="metadata", use_tools=False,
                 reply_to="q0" if index else None)
            through(ws, "chat.done")
    assert "你了解另一版的故事吗" in str(llm.prompts[-1])


@pytest.mark.parametrize("question", ["女一号是哪个演员？", "女主是谁？"])
def test_alias_lookup_uses_canonical_fact_note(tmp_path, question, monkeypatch):
    app, llm = _application(tmp_path)
    monkeypatch.setattr("app.api.ws_session.classify_field", lambda query: "female_lead")
    app.state.film.store.import_pack(FilmPack(entries=[FilmEntry(**dict(NOTE, topic="女主角", text="韩舒"))]))
    _, done = ask(app, question)
    assert not llm.prompts and "韩舒" in done["full_text"]


def test_multiple_disagreeing_leads_beyond_search_limit_do_not_enable_direct_reply(tmp_path, monkeypatch):
    app, llm = _application(tmp_path)
    monkeypatch.setattr("app.api.ws_session.classify_field", lambda query: "female_lead")
    # Put the contradictory record behind more than the normal top-five retrieval.
    notes = [FilmEntry(**dict(NOTE, topic="女主角", text=name, source=f"资料{i}", position_ms=1000 + i))
             for i, name in enumerate(["林安"] + ["韩舒"] * 6)]
    app.state.film.store.import_pack(FilmPack(entries=notes))
    _, done = ask(app, QUESTION)
    assert llm.prompts and done["film_timing"]["source"] != "notes"


def test_spoiler_guard_remains_in_short_fact_request(tmp_path):
    app, llm = _application(tmp_path)
    sid = app.state.watch_service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=True, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "one", text="导演是谁？", intent="metadata", use_tools=False)
        through(ws, "chat.done")
    assert "严格防剧透" in str(llm.prompts[0])


@pytest.mark.asyncio
async def test_specific_rating_platform_cannot_use_other_platform_cache(tmp_path):
    from app.cine.film_sources import metadata
    from app.cine.film_types import FilmDetails
    from app.schemas.common import MediaRef
    app, _ = _application(tmp_path)
    point = FilmPoint.from_ref(REF, 42000)
    details = FilmDetails(**DETAILS, rating=8.4)
    cat = app.state.cine_catalog
    cat.upsert_media_status(MediaRef(**REF), "watching", {"tmdb": 7.8, "douban": 6.2})
    value = await metadata(cat, point, "豆瓣评分是多少？", field="rating", details=details)
    assert value == {"本地片库": {"评分": {"douban": 6.2}}}
    value = await metadata(cat, point, "这剧ＴＭＤＢ评分呢", field="rating", details=details)
    assert value == {"播放器资料": {"评分": {"tmdb": 8.4}}}


@pytest.mark.parametrize("question", [
    "女主家里的姐姐是谁啊", "明年女一号谁来演", "女主角的本名叫啥",
    "奶奶的生日是什么年份呀", "导演是哪位的弟弟", "这部剧男女主演都有谁",
])
def test_unfamiliar_qualifiers_keep_context_even_with_cached_facts(tmp_path, question):
    app, llm = _application(tmp_path)
    app.state.film.store.import_pack(FilmPack(entries=[FilmEntry(**dict(NOTE, topic="女主角", text="韩舒"))]))
    _, done = ask(app, question, DETAILS)
    assert llm.prompts and "本次指向" in str(llm.prompts[0])
    assert done["film_timing"]["source"] == "main"


@pytest.mark.asyncio
async def test_late_answer_must_add_information():
    from app.watch.film import _first_answer
    partial = "播放器资料列出的演员有甲乙、丙丁等，未标明谁是女主角。"
    turn = BuddyTurn(False, "{}", QUESTION, "metadata")
    turn.timing.started -= 6
    release = asyncio.Event()

    async def main():
        yield "[emotion:neutral|evidence:done]"
        await release.wait()
        yield "播放器资料列出的演员有甲乙、"
        yield "丙丁等，未标明谁是女主角。"

    async with asyncio.timeout(1):
        stream = _first_answer(AsyncMock(return_value=""), main, True, turn, partial)
        assert await anext(stream) == partial
        release.set()
        assert not "".join([s async for s in stream])


def test_no_votes_should_not_discard_cached_credits(tmp_path):
    app, llm = _application(tmp_path)
    _, done = ask(app, "导演是谁？", dict(DETAILS, rating=0))
    assert not llm.prompts and "秦和" in done["full_text"]


def test_referenced_metadata_never_takes_the_unquoted_shortcut(tmp_path):
    app, llm = _application(tmp_path)
    sid = app.state.watch_service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    socket = TestClient(app).websocket_connect(f"/ws/v1/watch/room/{sid}?token=tok")
    with socket as ws:
        point = dict(watch_session_id=sid, position_ms=42000)
        send(ws, "watch.state", **point, spoiler_guard=False, user_turn=True)
        send(ws, "watch.subtitle_window", **point, cues=[])
        send(ws, "chat.send", "one", text="导演是谁？", intent="metadata", film_details=DETAILS,
             use_tools=False, reply_to="stale-message")
        through(ws, "chat.done")
    assert llm.prompts and "本次指向" in str(llm.prompts[0])


@pytest.mark.asyncio
async def test_film_catalog_keeps_known_versions_apart(tmp_path):
    from app.cine.film_sources import metadata
    from app.schemas.common import MediaRef

    app, _ = _application(tmp_path)
    catalog = app.state.cine_catalog
    older = MediaRef(**dict(REF, tmdb_id=780, media_key="tmdb:tv:780"))
    newer = MediaRef(**dict(REF, media_key="tmdb:tv:781"))
    catalog.upsert_media_status(older, "watched", {"tmdb": 4.25})
    assert catalog.ensure_media(newer)["media_key"] == newer.media_key
    assert not await metadata(catalog, FilmPoint.from_ref(REF, 42000), "TMDB评分", field="rating")
    catalog.upsert_media_status(newer, "watching", {"tmdb": 7.25})
    assert len(catalog.list_media()) == 2
    unresolved = FilmPoint.from_ref(dict(REF, tmdb_id=None), 42000)
    assert not await metadata(catalog, unresolved, "TMDB评分", field="rating")
    assert catalog.get_media(older.media_key)["watch_status"] == "watched"
    assert catalog.get_media(newer.media_key)["external_ratings"] == {"tmdb": 7.25}
    point = FilmPoint.from_ref(REF, 42000)
    assert await metadata(catalog, point, "TMDB评分", field="rating") == {"本地片库": {"评分": {"tmdb": 7.25}}}


@pytest.mark.asyncio
async def test_film_catalog_ambiguous_search_and_cached_versions(tmp_path):
    from app.cine.film_sources import metadata

    app, _ = _application(tmp_path)
    catalog = app.state.cine_catalog
    app.state.model_router.upsert_slot(SlotConfig(slot="tmdb", provider="tmdb", api_key="fixture",
                                                options={"enabled": True}))
    rows = [dict(WORK, tmdb_id=i, media_key=f"tmdb:tv:{i}", external_ratings={"tmdb": score})
            for i, score in [(780, 4.25), (781, 7.25)]]
    catalog.tmdb.search = AsyncMock(return_value=rows)
    catalog.tmdb.credits = AsyncMock(return_value={"导演": ["不确定"]})
    point = FilmPoint.from_ref(dict(REF, tmdb_id=None), 42000)
    assert not await metadata(catalog, point, "TMDB评分", field="rating")
    assert not await metadata(catalog, point, "导演是谁", field="director")
    catalog.tmdb.credits.assert_not_awaited()
    exact = FilmPoint.from_ref(REF, 42000)
    assert await metadata(catalog, exact, "TMDB评分", field="rating") == {"tmdb": {"评分": {"tmdb": 7.25}}}
    catalog.douban = catalog.plugins = None
    assert len(await catalog.search(WORK["title"], "tv")) == 2
    catalog.tmdb = None
    assert not await metadata(catalog, point, "TMDB评分", field="rating")


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [True, False])
async def test_film_catalog_rejects_old_mixed_key_or_zero_score(tmp_path, legacy):
    from contextlib import closing

    from app.cine.film_sources import metadata
    from app.schemas.common import MediaRef

    app, _ = _application(tmp_path)
    catalog = app.state.cine_catalog
    old = MediaRef(**dict(REF, tmdb_id=780, media_key="tmdb:tv:780"))
    catalog.upsert_media_status(old, "watched", {"tmdb": 4.25 if legacy else 0})
    if legacy:  # Historical title merge changed the ID but retained the old key and rating.
        with closing(catalog.db.connect()) as conn, conn:
            conn.execute("UPDATE media_items SET tmdb_id=781 WHERE media_key=?", (old.media_key,))
    point = FilmPoint.from_ref(REF if legacy else old.model_dump(), 42000)
    assert not await metadata(catalog, point, "TMDB评分", field="rating")


def test_character_name_never_uses_lead_actor_as_the_answer(tmp_path):
    app, llm = _application(tmp_path)
    app.state.film.store.import_pack(FilmPack(entries=[FilmEntry(**dict(NOTE, topic="女主角", text="韩舒"))]))
    _, done = ask(app, "女主在这部剧中叫什么名字？", DETAILS)
    assert done["film_timing"]["source"] == "main"
    prompt = str(llm.prompts[0])
    assert "本次指向" in prompt and "播放器资料" not in prompt and "韩舒" not in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["frame", "end", "interrupt", "main_first"])
async def test_film_turn_while_another_event_is_pending(tmp_path, monkeypatch, case):
    import json
    from types import SimpleNamespace

    from app.api.ws_session import _serve_session

    app, llm = _application(tmp_path)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    incoming, events = asyncio.Queue(), asyncio.Queue()
    pending, release, interrupt_read = asyncio.Event(), asyncio.Event(), asyncio.Event()
    interrupt_received = False

    def post(kind, **payload):
        incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({
            "type": kind, "id": "one", "ts": 1, "payload": payload,
        })})

    async def receive():
        nonlocal interrupt_received
        if interrupt_received:
            interrupt_read.set()  # The previous receive iteration finished processing the interrupt.
        frame = await incoming.get()
        interrupt_received = "audio.interrupt" in frame.get("text", "")
        return frame

    async def send_json(event):
        if case == "interrupt" and event["type"] == "avatar.command" and not event["payload"]["speaking"]:
            pending.set()
            await release.wait()
        events.put_nowait(event)

    async def ingest(*args, **kwargs):
        pending.set()
        await release.wait()
        return {"vision_status": "ready"}

    async def main(slot, messages):
        if case in ("end", "main_first"):
            pending.set()
            await release.wait()
        yield "[emotion:neutral|evidence:done] 核实后的主模型正文。"

    async def until(kind):
        captured = []
        while True:
            item = await events.get()
            captured.append(item)
            if item["type"] == kind:
                return captured

    monkeypatch.setattr(service, "ingest_keyframe", ingest)
    monkeypatch.setattr(llm, "stream", main)
    monkeypatch.setattr("app.watch.film.FIRST_EVIDENCE_SECONDS", 0.03)
    socket = SimpleNamespace(app=app, receive=receive, send_json=send_json, accept=AsyncMock())
    connection = asyncio.create_task(_serve_session(socket, room_id=sid, participants=service.list_participants(sid)))
    point = {"watch_session_id": sid, "position_ms": 42000}
    post("watch.state", **point, spoiler_guard=False, user_turn=True)
    post("watch.subtitle_window", **point, cues=[])
    try:
        async with asyncio.timeout(4):
            if case == "frame":
                post("watch.keyframe", **point, reason="user_ask", image_base64="c3ludGhldGlj")
                await pending.wait()
            question = "导演是谁？" if case == "frame" else QUESTION
            post("chat.send", text=question, intent="metadata", film_details=DETAILS, use_tools=False)
            await pending.wait()
            if case == "end":
                ended = await service.end_session(sid)
                assert ended["session"]["status"] == "completed"
                release.set()
            if case == "interrupt":
                post("audio.interrupt", turn_id="one")
                await interrupt_read.wait()
                release.set()
            if case == "main_first":
                first = (await until("chat.delta"))[-1]["payload"]["delta"]
                assert "未标明" in first
                await asyncio.sleep(0.015)
                release.set()
            captured = await asyncio.wait_for(until("chat.done"), 0.75)
            done = captured[-1]["payload"]
            if case == "frame":
                assert "秦和" in done["full_text"] and done["film_timing"]["main_ms"] == -1
            if case in ("end", "interrupt"):
                assert done["interrupted"] is True
            if case == "end":
                assert not any(e["type"] == "chat.delta" for e in captured)
            if case == "main_first":
                t = done["film_timing"]
                # The receive-based deadline may already have elapsed when the main stream starts.
                assert t["fallback"] and t["first_ms"] >= 30
                assert 0 <= t["main_ms"] <= t["first_ms"]
                assert t["first_ms"] < t["main_first_ms"] <= t["total_ms"]
    finally:
        release.set()
        incoming.put_nowait({"type": "websocket.disconnect"})
        await asyncio.wait_for(connection, 4)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["retire_delta", "retire_done", "delay_delta", "interrupt_done"])
async def test_pc_turn_rechecks_owner_at_send_lock(tmp_path, monkeypatch, action):
    import json
    from types import SimpleNamespace

    from app.api.ws_session import _serve_session

    app, _ = _application(tmp_path)
    service = app.state.watch_service
    sid = service.create_session("persona-default", "webhtv_pc", REF, proactive_mode="quiet")["id"]
    incoming, sent = asyncio.Queue(), []
    locked, queued, release, finished = (asyncio.Event() for _ in range(4))
    point = dict(watch_session_id=sid, position_ms=42000)

    def post(kind, **payload):
        incoming.put_nowait({"type": "websocket.receive", "text": json.dumps({
            "type": kind, "id": "turn", "ts": 1, "payload": payload,
        })})

    async def send_json(event):
        if event["type"] == "chat.status":
            locked.set()
            await release.wait()
        sent.append(event)

    async def reply(*args, emit, turn_id, buddy, **kwargs):
        # Isolate the WS commit boundary from cancellation in the provider task.
        blocker = asyncio.create_task(emit("chat.status", {"turn_id": turn_id, "stage": "thinking"}))
        await locked.wait()
        result = {"turn_id": turn_id, "interrupted": False, "full_text": "旧正文"}
        queued.set()
        if action.endswith("delta"):
            await emit("chat.delta", {"turn_id": turn_id, "delta": "旧正文"})
        await emit("chat.done", result)
        await blocker
        finished.set()
        return result

    monkeypatch.setattr(app.state.chat_orchestrator, "handle_chat_turn", reply)
    ws = SimpleNamespace(app=app, receive=incoming.get, send_json=send_json, accept=AsyncMock())
    connection = asyncio.create_task(_serve_session(ws, room_id=sid, participants=service.list_participants(sid)))
    try:
        async with asyncio.timeout(3):
            post("watch.state", **point, spoiler_guard=False, user_turn=True)
            post("chat.send", intent="metadata", text=QUESTION, use_tools=False)
            await queued.wait()
            owner = app.state.pc_watch_owners[sid]
            if action.startswith("retire"):
                post("watch.state", **point, spoiler_guard=False, user_turn=True)
                await owner.cancel.wait()
                assert app.state.pc_watch_owners[sid] is not owner
            elif action == "interrupt_done":
                post("audio.interrupt", turn_id="turn")
                await owner.cancel.wait()
            else:
                await asyncio.sleep(0.06)
            release.set()
            await finished.wait()
            if action.startswith("retire"):
                assert [event["type"] for event in sent] == ["chat.status"]
                assert not owner.buddy.replies
            elif action == "interrupt_done":
                assert sent[-1]["payload"]["interrupted"] and not owner.buddy.replies
            else:
                assert sent[-1]["payload"]["film_timing"]["first_ms"] >= 50
    finally:
        release.set()
        incoming.put_nowait({"type": "websocket.disconnect"})
        await asyncio.wait_for(connection, 3)


@pytest.mark.asyncio
async def test_no_title_fallback_among_conflicting_known_and_unidentified_versions(tmp_path):
    from app.cine.film_sources import metadata

    app, _ = _application(tmp_path)
    cat = app.state.cine_catalog
    app.state.model_router.upsert_slot(SlotConfig(slot="douban", provider="douban", options={"enabled": True}))
    another = dict(WORK, tmdb_id=780, media_key="tmdb:tv:780")
    unknown = dict(WORK, media_key="douban:tv:302", douban_id="302", external_ratings={"douban": 6.2})
    cat.douban.search = AsyncMock(return_value=[another, unknown])
    point = FilmPoint.from_ref(REF, 42000)
    assert not await metadata(cat, point, "豆瓣评分", field="rating")
    cat.douban.search = AsyncMock(return_value=[unknown])
    assert await metadata(cat, point, "豆瓣评分", field="rating") == {"douban": {"评分": {"douban": 6.2}}}


@pytest.mark.asyncio
async def test_clean_provider_version_can_be_saved_beside_a_legacy_mixed_key(tmp_path):
    from contextlib import closing

    from app.cine.film_sources import metadata
    from app.schemas.common import MediaRef

    app, _ = _application(tmp_path)
    cat = app.state.cine_catalog
    old = MediaRef(**dict(REF, tmdb_id=780, media_key="tmdb:tv:780"))
    cat.upsert_media_status(old, "watched", {"tmdb": 4.25})
    with closing(cat.db.connect()) as conn, conn:
        conn.execute("UPDATE media_items SET tmdb_id=781 WHERE media_key=?", (old.media_key,))
    clean = MediaRef(**dict(REF, media_key="tmdb:tv:781"))
    restored = cat.upsert_media_status(clean, "watching", {"tmdb": 7.25})
    assert restored["media_key"] == clean.media_key
    assert cat.get_media(old.media_key)["external_ratings"] == {"tmdb": 4.25}
    assert await metadata(cat, FilmPoint.from_ref(REF, 42000), "TMDB评分", field="rating") == {
        "本地片库": {"评分": {"tmdb": 7.25}}}
