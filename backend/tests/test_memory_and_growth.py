import asyncio
import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import Database
from app.main import create_app
from app.memory.consolidator import MemoryConsolidator
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.memory.tokenizer import build_search_tokens


class FakeConsolidationLLM:
    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        return json.dumps({
            "memories": [
                {
                    "kind": "disliked",
                    "summary": "讨厌悬疑剧强行降智的误会桥段",
                    "detail": "用户在聊《隐秘的角落》时强调不能接受主角强行不沟通",
                    "importance": 4,
                }
            ],
            "taste_traits": [
                {"category": "trope_dislike", "label": "强行降智误会", "confidence": 0.9}
            ],
            "supersede_ids": [],
        }, ensure_ascii=False)

    async def embed(self, text: str) -> list[float] | None:
        return [1.0, 0.0] if "降智" in text else [0.0, 1.0]


@pytest.mark.asyncio
async def test_memory_recall_supersede_and_bond_progression(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = MemoryStore(db)
    bond = BondEngine(db)
    m1 = store.add_memory(
        persona_id="persona-default", kind="prediction",
        summary="看第3集时猜管家是真凶", detail="结果第6集反转",
        media_ref_key="tmdb:tv:100", importance=4, embedding=[0.8, 0.2],
    )
    hits = store.recall("persona-default", query="管家真凶", media_ref_key="tmdb:tv:100")
    assert hits and hits[0]["id"] == m1["id"]

    consolidator = MemoryConsolidator(db, store, bond, FakeConsolidationLLM())
    store.append_message("persona-default", "sess-1", "user", "我最讨厌悬疑剧里主角强行降智")
    result = await consolidator.consolidate_messages("persona-default", "sess-1")
    assert result["added_count"] == 1
    traits = store.list_taste_traits("persona-default")
    assert any(t["label"] == "强行降智误会" for t in traits)

    bond.record_watch_progress("persona-default", added_minutes=200, completed_delta=3)
    for idx in range(15):
        store.add_memory("persona-default", "episodic", f"共同观影记忆{idx}", "细节", importance=3)
    state = bond.evaluate("persona-default")
    assert state["bond_stage"] == "watch_buddy"


PERSONA = "persona-default"
API = "/api/v1"


@pytest.fixture
def store(tmp_path: Path) -> MemoryStore:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    return MemoryStore(db)


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path, api_token="test-token"))
    with TestClient(app) as http:
        http.headers["Authorization"] = "Bearer test-token"
        yield http


def test_search_tokenizes_chinese_and_mixed_ascii() -> None:
    assert build_search_tokens("悬疑剧情，猫! ABC123 2001") == "悬疑 疑剧 剧情 猫 abc123 2001"
    assert build_search_tokens("猫，狗") == "猫 狗"
    assert build_search_tokens("𠀀𠀁") == "𠀀𠀁"
    assert build_search_tokens("!? 🌙") == ""


def test_fts_accepts_punctuation_and_long_queries(store: MemoryStore) -> None:
    match = store.add_memory(PERSONA, "fact", "海边的悬疑故事", "Director Nolan")
    store.add_memory(PERSONA, "fact", "晚饭后散步")
    for query in ('"悬疑":(???*) + -[NOLAN]', "悬疑 " + " ".join(f"word{i}" for i in range(1201))):
        assert [item["id"] for item in store.list_memories(PERSONA, query=query)] == [match["id"]]
    assert store.list_memories(PERSONA, query='!{}^"*-?') == []


def test_hybrid_recall_uses_each_signal_and_only_tracks_returned_memories(store: MemoryStore) -> None:
    keyword = store.add_memory(PERSONA, "prediction", "剧中管家的真凶线索", embedding=[0.0, 1.0])
    vector = store.add_memory(PERSONA, "fact", "书桌上的纸条", embedding=[0.2, 0.0])
    media = store.add_memory(PERSONA, "episodic", "一起看完片尾", media_ref_key="tmdb:tv:100",
                             embedding=[100.0, 100.0])
    old = store.add_memory(PERSONA, "prediction", "管家是真凶", importance=5,
                           media_ref_key="tmdb:tv:100", embedding=[1.0, 0.0])
    store.supersede(old["id"], keyword["id"])
    with pytest.raises(ValueError):
        store.supersede(keyword["id"], old["id"])

    assert store.recall(PERSONA, "管家真凶", limit=1)[0]["id"] == keyword["id"]
    assert store.recall(PERSONA, "无关", query_embedding=[1.0, 0.0], limit=1)[0]["id"] == vector["id"]
    assert store.recall(PERSONA, "管家真凶", "tmdb:tv:100", [1.0, 0.0], limit=1)[0]["id"] == media["id"]
    hit = store.recall(PERSONA, "管家真凶", limit=1)[0]
    assert hit["recall_count"] == 2 and hit["last_recalled_at"]
    assert store.get_memory(old["id"])["recall_count"] == 0
    assert store.get_memory(keyword["id"])["last_recalled_at"] == hit["last_recalled_at"]
    assert {m["id"] for m in store.list_memories(PERSONA, include_superseded=True)} == {
        keyword["id"], vector["id"], media["id"], old["id"],
    }


def test_recall_breaks_ties_by_recency_and_importance(store: MemoryStore) -> None:
    recent = store.add_memory(PERSONA, "fact", "series", importance=5)
    stale = store.add_memory(PERSONA, "fact", "series", importance=5)
    low = store.add_memory(PERSONA, "fact", "series", importance=1)
    with closing(store.db.connect()) as conn, conn:
        conn.execute("UPDATE memories SET created_at = ? WHERE id = ?", ("2000-01-01 00:00:00", stale["id"]))
    hits = [row["id"] for row in store.recall(PERSONA, "series", query_embedding=[1.0, 0.0])]
    assert hits[0] == recent["id"]
    assert set(hits) == {recent["id"], stale["id"], low["id"]}


def test_message_history_is_chronological_within_a_session(store: MemoryStore) -> None:
    contents = ["first", "second", "third"]
    rows = [store.append_message(PERSONA, "s", "user", text) for text in contents]
    store.append_message(PERSONA, "other", "assistant", "another conversation")
    assert [m["content"] for m in store.list_messages(PERSONA, "s", limit=2)] == contents[1:]
    store.mark_messages_consolidated([rows[0]["id"], rows[2]["id"]])
    assert store.list_messages(PERSONA, "s", unconsolidated_only=True) == [
        {**rows[1], "consolidated": 0},
    ]


def test_bond_thresholds_milestones_and_active_memory_count(store: MemoryStore) -> None:
    bond = BondEngine(store.db)
    memories = []

    def remember_until(count: int) -> None:
        for index in range(len(memories), count):
            memories.append(store.add_memory(PERSONA, "episodic", f"Memory {index}"))

    remember_until(14)
    state = bond.record_watch_progress(PERSONA, added_minutes=180)
    assert state["bond_stage"] == "acquaintance"
    assert [m["code"] for m in state["newly_unlocked"]] == ["first_memory"]
    remember_until(15)
    state = bond.evaluate(PERSONA)
    assert state["bond_stage"] == "watch_buddy"
    assert [m["code"] for m in state["newly_unlocked"]] == ["three_titles_buddy"]
    state = bond.record_watch_progress(PERSONA, completed_delta=10)
    assert state["bond_stage"] == "watch_buddy"
    assert {m["code"] for m in state["newly_unlocked"]} == {"first_watch_complete", "ten_titles_friend"}
    remember_until(50)
    assert bond.evaluate(PERSONA)["bond_stage"] == "close_friend"
    remember_until(119)
    assert bond.record_watch_progress(PERSONA, added_minutes=1320)["bond_stage"] == "close_friend"
    remember_until(120)
    assert bond.evaluate(PERSONA)["bond_stage"] == "soulmate_critic"
    assert bond.evaluate(PERSONA)["newly_unlocked"] == []
    store.supersede(memories[0]["id"], memories[1]["id"])
    state = bond.evaluate(PERSONA)
    assert state["active_memory_count"] == 119 and state["bond_stage"] == "close_friend"
    assert (state["total_watch_minutes"], state["completed_titles_count"]) == (1500, 10)
    assert {m["code"] for m in state["milestones"]} == {
        "first_memory", "first_watch_complete", "three_titles_buddy", "ten_titles_friend",
    }


def test_title_milestones_can_unlock_before_the_relationship_stage(store: MemoryStore) -> None:
    state = BondEngine(store.db).record_watch_progress(PERSONA, completed_delta=3)
    assert state["bond_stage"] == "acquaintance"
    assert {m["code"] for m in state["newly_unlocked"]} == {"first_watch_complete", "three_titles_buddy"}


def test_persona_crud_and_index_cleanup(client: TestClient) -> None:
    assert client.get(f"{API}/personas", headers={"Authorization": ""}).status_code == 401
    assert [row["id"] for row in client.get(f"{API}/personas").json()] == [PERSONA]
    created = client.post(f"{API}/personas", json={"name": "阿影", "watch_chattiness": "quiet"})
    assert created.is_success
    persona = created.json()
    path = f"{API}/personas/{persona['id']}"
    assert client.get(path).json() == persona
    patched = client.patch(path, json={"name": "片片", "user_nickname": "影迷"}).json()
    assert (patched["name"], patched["user_nickname"], patched["watch_chattiness"]) == ("片片", "影迷", "quiet")
    assert client.patch(path, json={"bond_stage": "soulmate_critic"}).status_code == 422
    assert client.patch(path, json={"name": None}).status_code == 422
    assert client.post(f"{path}/memories", json={"kind": "fact", "summary": "月亮"}).is_success
    assert client.delete(path).is_success
    assert client.get(path).status_code == 404
    assert client.get(f"{path}/bond").status_code == 404
    assert client.delete(f"{API}/personas/{PERSONA}").status_code == 400
    with closing(client.app.state.db.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM memories_fts").fetchone()[0] == 0


def test_memory_rest_crud_reindexes_edited_text(client: TestClient) -> None:
    path = f"{API}/personas/{PERSONA}/memories"
    payload = {"kind": "preference", "summary": "喜欢悬疑", "media_ref_key": "media:1", "embedding": [1, 0]}
    assert client.post(path, json=payload, headers={"Authorization": ""}).status_code == 401
    assert client.post(path, json={**payload, "kind": "unknown"}).status_code == 422
    assert client.post(f"{API}/personas/missing/memories", json=payload).status_code == 404
    response = client.post(path, json=payload)
    assert response.is_success
    memory = response.json()
    assert client.get(path, params={"query": "悬疑", "kind": "preference"}).json() == [memory]
    assert client.get(path, params={"kind": "fact"}).json() == []
    item_path = f"{API}/memories/{memory['id']}"
    assert client.patch(item_path, json={"summary": None}).status_code == 422
    assert client.patch(item_path, json={"detail": None}).status_code == 422
    patched = client.patch(item_path, json={"summary": "喜欢动画", "media_ref_key": None})
    assert patched.is_success and patched.json()["embedding"] is None and patched.json()["media_ref_key"] is None
    assert client.get(path, params={"query": "悬疑"}).json() == []
    assert client.get(path, params={"query": "动画"}).json() == [patched.json()]
    assert client.delete(item_path).is_success
    assert client.delete(item_path).status_code == 404
    assert client.get(path).json() == []
    with closing(client.app.state.db.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM memories_fts").fetchone()[0] == 0


@pytest.mark.parametrize("style", ["item", "nested", "collection"])
def test_diary_rest_crud_in_each_path_form(client: TestClient, style: str) -> None:
    path = f"{API}/personas/{PERSONA}/diaries"
    payload = {
        "title": "午夜放映", "watched_date": "2026-12-23", "highlights": ["片尾"],
        "media_ref": {"media_key": "tmdb:movie:10", "media_type": "movie", "title": "午夜放映"},
        "user_rating": 8.5,
    }
    assert client.post(path, json={"watch_session_id": "missing", "title": "bad"}).status_code == 422
    response = client.post(path, json=payload)
    assert response.is_success
    diary = response.json()
    assert all(diary[key] == value for key, value in payload.items())
    diary_id = diary["id"]
    assert client.get(path).json() == [diary]
    other_id = client.post(f"{API}/personas", json={"name": "另一位影伴"}).json()["id"]
    other_path = f"{API}/personas/{other_id}/diaries"
    assert client.get(other_path).json() == []
    assert client.delete(f"{other_path}/{diary_id}").status_code == 404
    item_path, params = {
        "item": (f"{API}/diaries/{diary_id}", {}),
        "nested": (f"{path}/{diary_id}", {}),
        "collection": (path, {"diary_id": diary_id}),
    }[style]
    assert client.patch(item_path, params=params, json={"watch_session_id": "missing"}).status_code == 422
    patched = client.patch(item_path, params=params, json={"summary": "有意思", "user_rating": None})
    assert patched.is_success
    assert patched.json()["media_ref"] == payload["media_ref"]
    assert (patched.json()["summary"], patched.json()["user_rating"]) == ("有意思", None)
    assert client.delete(item_path, params=params).is_success
    assert client.get(path).json() == []
    assert client.delete(item_path, params=params).status_code == 404


def test_bond_endpoint_reports_milestones_and_deletable_traits(client: TestClient) -> None:
    store = client.app.state.memory_store
    store.add_memory(PERSONA, "fact", "喜欢夜场")
    first = store.upsert_taste_trait(PERSONA, "mood_pref", "安静")
    trait = store.upsert_taste_trait(PERSONA, "mood_pref", "安静", confidence=0.8, evidence_delta=2)
    assert trait["id"] == first["id"] and trait["evidence_count"] == 3
    path = f"{API}/personas/{PERSONA}/bond"
    state = client.get(path).json()
    assert state["bond_stage"] == "acquaintance" and state["active_memory_count"] == 1
    assert [m["code"] for m in state["milestones"]] == ["first_memory"]
    assert state["taste_traits"] == [trait]
    assert client.get(path).json()["newly_unlocked"] == []
    trait_path = f"{API}/taste-traits/{trait['id']}"
    assert client.delete(trait_path).is_success
    assert client.get(path).json()["taste_traits"] == []
    assert client.delete(trait_path).status_code == 404


class ScriptedLLM:
    def __init__(self, reply: str, fail_embedding: bool = False) -> None:
        self.reply = reply
        self.fail_embedding = fail_embedding
        self.prompts: list[list[dict]] = []

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        assert slot == "memory" and json_mode
        self.prompts.append(messages)
        return self.reply

    async def embed(self, text: str) -> list[float] | None:
        if self.fail_embedding:
            raise RuntimeError("embedding provider unavailable")
        return None


async def test_consolidation_validates_model_edits_and_keeps_personas_isolated(client: TestClient) -> None:
    app = client.app
    store = app.state.memory_store
    other = client.post(f"{API}/personas", json={"name": "Other"}).json()["id"]
    old = store.add_memory(PERSONA, "fact", "旧线索")
    foreign = store.add_memory(other, "fact", "别的角色才知道")
    stale = store.add_memory(PERSONA, "fact", "已覆盖，不读进上下文")
    store.supersede(stale["id"], old["id"])
    store.append_message(PERSONA, "s", "user", "线索变了")
    store.append_message(PERSONA, "elsewhere", "user", "另一个会话")
    store.append_message(other, "s", "user", "别的角色的消息")
    payload = {
        "memories": [
            {"kind": "not-a-kind", "summary": "无效"},
            {"kind": "fact", "summary": "新线索", "importance": 4},
            {"kind": "fact", "summary": "无效重要度", "importance": 9},
        ],
        "taste_traits": [
            {"category": "pacing_pref", "label": "节奏快", "confidence": 0.9},
            {"category": "invalid", "label": "无效"},
        ],
        "supersede_ids": [None, old["id"], foreign["id"], "missing", old["id"], stale["id"]],
    }
    llm = ScriptedLLM("```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```", fail_embedding=True)
    result = await MemoryConsolidator(app.state.db, store, app.state.bond_engine, llm).consolidate_messages(PERSONA, "s")
    assert result == {
        "added_count": 1, "superseded_count": 1, "traits_updated": 1,
        "bond_stage": "acquaintance", "new_milestone": "first_memory",
    }
    prompt = "\n".join(message["content"] for message in llm.prompts[0])
    assert old["id"] in prompt and "旧线索" in prompt and "线索变了" in prompt
    assert foreign["id"] not in prompt and "别的角色的消息" not in prompt and stale["id"] not in prompt
    active, = store.list_memories(PERSONA)
    assert active["summary"] == "新线索" and active["source_session_id"] == "s" and active["embedding"] is None
    assert store.get_memory(old["id"])["superseded_by"] == active["id"]
    assert store.get_memory(foreign["id"])["superseded_by"] is None
    assert store.get_memory(stale["id"])["superseded_by"] == old["id"]
    assert [t["label"] for t in store.list_taste_traits(PERSONA)] == ["节奏快"]
    assert store.list_messages(PERSONA, "s", unconsolidated_only=True) == []
    assert len(store.list_messages(PERSONA, "elsewhere", unconsolidated_only=True)) == 1
    assert len(store.list_messages(other, "s", unconsolidated_only=True)) == 1


@pytest.mark.parametrize("bad", [
    "not JSON", "```json\n{\n```", "[]", '{"memories": null}', '{"unrelated": true}',
])
async def test_invalid_consolidation_can_be_retried(store: MemoryStore, bad: str) -> None:
    llm = ScriptedLLM(bad)
    consolidator = MemoryConsolidator(store.db, store, BondEngine(store.db), llm)
    assert (await consolidator.consolidate_messages(PERSONA, "s"))["added_count"] == 0
    assert llm.prompts == []
    store.append_message(PERSONA, "s", "user", "A memorable scene")
    assert (await consolidator.consolidate_messages(PERSONA, "s"))["added_count"] == 0
    assert store.list_memories(PERSONA) == []
    assert len(store.list_messages(PERSONA, "s", unconsolidated_only=True)) == 1
    llm.reply = json.dumps({"memories": [{"kind": "fact", "summary": "A memorable scene"}]})
    assert (await consolidator.consolidate_messages(PERSONA, "s"))["added_count"] == 1
    assert store.list_messages(PERSONA, "s", unconsolidated_only=True) == []


async def test_concurrent_consolidation_does_not_apply_the_same_batch_twice(store: MemoryStore) -> None:
    barrier = asyncio.Barrier(2)

    class OverlappingLLM(ScriptedLLM):
        async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
            await barrier.wait()
            return await super().complete(slot, messages, json_mode)

    store.append_message(PERSONA, "s", "user", "I like fast edits")
    llm = OverlappingLLM(json.dumps({
        "memories": [{"kind": "preference", "summary": "likes fast edits"}],
        "taste_traits": [{"category": "pacing_pref", "label": "fast"}],
    }))
    workers = [MemoryConsolidator(store.db, store, BondEngine(store.db), llm) for _ in range(2)]
    async with asyncio.timeout(10):
        results = await asyncio.gather(*(w.consolidate_messages(PERSONA, "s") for w in workers))
    assert sorted(result["added_count"] for result in results) == [0, 1]
    assert len(store.list_memories(PERSONA)) == 1
    assert store.list_taste_traits(PERSONA)[0]["evidence_count"] == 1


async def test_consolidation_sends_json_instructions_and_only_relevant_data(store: MemoryStore) -> None:
    old = store.add_memory(PERSONA, "inside_joke", "冷笑话", embedding=[3.0, 4.0])
    store.append_message(PERSONA, "s", "danmaku", "熟悉的梗")
    llm = ScriptedLLM(json.dumps({"memories": [], "supersede_ids": [old["id"]]}))
    worker = MemoryConsolidator(store.db, store, BondEngine(store.db), llm)
    result = await worker.consolidate_messages(PERSONA, "s")
    prompt = llm.prompts[0]
    assert all(m["role"] in {"system", "user", "assistant"} for m in prompt)
    instructions = prompt[0]["content"]
    assert all(key in instructions for key in ("JSON", "memories", "taste_traits", "supersede_ids"))
    text = "".join(m["content"] for m in prompt)
    assert "熟悉的梗" in text and old["id"] in text and "embedding" not in text
    assert result["superseded_count"] == 0 and store.get_memory(old["id"])["superseded_by"] is None
    assert not store.list_messages(PERSONA, "s", unconsolidated_only=True)


async def test_bad_model_fields_do_not_pollute_the_batch(store: MemoryStore) -> None:
    store.append_message(PERSONA, "s", "user", "喜欢配乐")
    llm = ScriptedLLM(json.dumps({
        "memories": [
            {"kind": "fact", "summary": None},
            {"kind": "fact", "summary": "无效", "media_ref_key": {}},
            {"kind": "preference", "summary": "喜欢配乐"},
        ],
        "taste_traits": [{"category": "genre_like", "label": None}],
    }))
    worker = MemoryConsolidator(store.db, store, BondEngine(store.db), llm)
    result = await worker.consolidate_messages(PERSONA, "s")
    assert result["added_count"] == 1 and result["traits_updated"] == 0
    assert [m["summary"] for m in store.list_memories(PERSONA)] == ["喜欢配乐"]


def test_diaries_only_accept_watch_sessions_owned_by_the_persona(client: TestClient) -> None:
    with closing(client.app.state.db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO watch_sessions(id, persona_id, client_type, media_ref_json) "
            "VALUES (?, ?, ?, ?)", ("watch", PERSONA, "web_local", "{}"),
        )
    other = client.post(f"{API}/personas", json={"name": "Other"}).json()["id"]
    path = f"{API}/personas/{other}/diaries"
    link = {"watch_session_id": "watch", "title": "放映"}
    assert client.post(f"{API}/personas/{PERSONA}/diaries", json=link).is_success
    assert client.post(path, json=link).status_code == 422
    diary = client.post(path, json={"title": "另一场放映"}).json()
    assert client.patch(f"{API}/diaries/{diary['id']}", json=link).status_code == 422
    assert client.get(path).json() == [diary]
