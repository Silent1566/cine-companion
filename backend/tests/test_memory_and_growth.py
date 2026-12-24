import asyncio
import json
import sqlite3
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


def indexed_ids(store: MemoryStore) -> list[str]:
    with closing(store.db.connect()) as conn:
        return [row[0] for row in conn.execute("SELECT memory_id FROM memories_fts")]


def test_superseded_alpha_does_not_change_bm25_document_frequency(store: MemoryStore) -> None:
    alpha = store.add_memory(PERSONA, "fact", "alpha", importance=5)
    store.add_memory(PERSONA, "fact", "beta", importance=1)
    gamma = store.add_memory(PERSONA, "fact", "gamma")
    assert store.recall(PERSONA, "alpha beta", limit=1)[0]["id"] == alpha["id"]
    duplicate = store.add_memory(PERSONA, "fact", "alpha")
    store.supersede(duplicate["id"], gamma["id"])
    assert store.recall(PERSONA, "alpha beta", limit=1)[0]["id"] == alpha["id"]
    assert duplicate["id"] not in indexed_ids(store)


def test_superseded_edit_is_searchable_only_in_history(store: MemoryStore) -> None:
    old = store.add_memory(PERSONA, "fact", "former")
    current = store.add_memory(PERSONA, "fact", "current")
    store.supersede(old["id"], current["id"])
    edited = store.update_memory(old["id"], summary="改正前的线索", detail="Archived clue")
    assert indexed_ids(store) == [current["id"]]
    for query in ("线索", '"ARCHIVED":*'):
        assert not store.list_memories(PERSONA, query=query)
        assert store.list_memories(PERSONA, query=query, include_superseded=True) == [edited]
    assert store.list_memories(PERSONA, query="current", include_superseded=True) == [current]
    assert not store.list_memories(PERSONA, query="former", include_superseded=True)
    assert store.delete_memory(current["id"])
    assert indexed_ids(store) == [old["id"]]
    assert store.list_memories(PERSONA, query="线索")[0]["id"] == old["id"]


def test_reopening_store_removes_legacy_superseded_fts_entries(store: MemoryStore) -> None:
    obsolete = store.add_memory(PERSONA, "fact", "before")
    active = store.add_memory(PERSONA, "fact", "after")
    # Reproduce the previous release: both rows were indexed even after replacement.
    with closing(store.db.connect()) as conn, conn:
        conn.execute("UPDATE memories SET superseded_by = ? WHERE id = ?",
                     (active["id"], obsolete["id"]))
    reopened = MemoryStore(store.db)
    assert indexed_ids(reopened) == [active["id"]]
    assert reopened.list_memories(PERSONA, query="before", include_superseded=True)[0]["id"] == obsolete["id"]


def test_reopening_legacy_store_backfills_active_and_historical_search(tmp_path: Path) -> None:
    db = Database(tmp_path / "legacy.db")
    db.initialize()
    # Both records predate diacritic folding. Only the replacement belongs in FTS.
    with closing(db.connect()) as conn, conn:
        conn.executemany(
            """INSERT INTO memories(id, persona_id, kind, summary, detail, search_tokens, superseded_by)
            VALUES (?, ?, 'fact', 'Amélie', 'Straße', 'am lie stra e', ?)""",
            [("current", PERSONA, None), ("previous", PERSONA, "current")],
        )
        conn.execute(
            """INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens)
            SELECT id, persona_id, summary, detail, search_tokens FROM memories WHERE superseded_by IS NULL"""
        )

    for _ in range(2):
        reopened = MemoryStore(db)
        for query in ("amelie", "Amélie", "strasse"):
            history = reopened.list_memories(PERSONA, query=query, include_superseded=True)
            assert {row["id"] for row in history} == {"current", "previous"}
            active = reopened.list_memories(PERSONA, query=query)
            assert [row["id"] for row in active] == ["current"]
        assert indexed_ids(reopened) == ["current"]


def test_deleting_intermediate_replacement_preserves_all_predecessors(store: MemoryStore) -> None:
    first = store.add_memory(PERSONA, "fact", "old")
    other = store.add_memory(PERSONA, "fact", "older")
    middle = store.add_memory(PERSONA, "fact", "middle")
    last = store.add_memory(PERSONA, "fact", "current")
    for memory in (first, other):
        store.supersede(memory["id"], middle["id"])
    store.supersede(middle["id"], last["id"])

    assert store.delete_memory(middle["id"])
    for memory in (first, other):
        assert store.get_memory(memory["id"])["superseded_by"] == last["id"]
    assert store.list_memories(PERSONA) == [last]
    assert not store.list_memories(PERSONA, query="middle", include_superseded=True)
    assert [m["id"] for m in store.recall(PERSONA, "old")] == [last["id"]]


def test_deleting_terminal_replacement_restores_only_direct_predecessor(store: MemoryStore) -> None:
    first = store.add_memory(PERSONA, "fact", "old")
    middle = store.add_memory(PERSONA, "fact", "middle")
    last = store.add_memory(PERSONA, "fact", "current")
    store.supersede(first["id"], middle["id"])
    store.supersede(middle["id"], last["id"])
    assert indexed_ids(store) == [last["id"]]
    assert store.delete_memory(last["id"])
    assert indexed_ids(store) == [middle["id"]]
    assert store.list_memories(PERSONA) == [middle]
    assert store.get_memory(first["id"])["superseded_by"] == middle["id"]
    assert store.list_memories(PERSONA, query="middle") == [middle]
    store.add_memory(PERSONA, "fact", "distractor", importance=5)
    assert store.recall(PERSONA, "middle", limit=1)[0]["id"] == middle["id"]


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


@pytest.mark.parametrize("mutation", ["delete", "supersede"])
def test_recall_revalidates_candidates_before_writing_counters(
    store: MemoryStore, mutation: str,
) -> None:
    selected = store.add_memory(PERSONA, "fact", "needle")
    fallback = store.add_memory(PERSONA, "fact", "replacement")
    writes = []

    def before_write(sql: str) -> None:
        # Commit on a separate connection precisely at the reader/writer handoff.
        if not writes and sql.startswith("BEGIN"):
            if mutation == "delete":
                store.delete_memory(selected["id"])
            else:
                store.supersede(selected["id"], fallback["id"])
            writes.append(sql)

    class RacingDatabase(Database):
        def connect(self):
            conn = super().connect()
            conn.set_trace_callback(before_write)
            return conn

    reader = MemoryStore(RacingDatabase(store.db.db_path))
    hits = reader.recall(PERSONA, "needle", limit=1)
    assert writes
    assert [hit["id"] for hit in hits] == [fallback["id"]]
    assert store.get_memory(fallback["id"])["recall_count"] == 1
    if mutation == "supersede":
        assert store.get_memory(selected["id"])["recall_count"] == 0
    else:
        assert store.get_memory(selected["id"]) is None


def test_inactive_fts_hit_does_not_dilute_active_keyword_score(store: MemoryStore) -> None:
    # The rare term has a high BM25 score, but it occurs only in obsolete text.
    active = store.add_memory(PERSONA, "fact", "paper", importance=1)
    obsolete = store.add_memory(PERSONA, "fact", "paper saffron")
    distractor = store.add_memory(PERSONA, "fact", "unrelated", importance=5)
    store.supersede(obsolete["id"], distractor["id"])
    assert store.recall(PERSONA, "paper saffron", limit=1)[0]["id"] == active["id"]
    assert store.get_memory(obsolete["id"])["recall_count"] == 0


def test_recall_scores_keyword_matches_outside_the_fts_pool(store: MemoryStore) -> None:
    # At limit 8, the shorter hits fill all 64 FTS slots. The importance
    # pool still selects the slightly longer hit, which must get its BM25 score.
    for _ in range(64):
        store.add_memory(PERSONA, "fact", "piano in final scene", importance=1)
    important = store.add_memory(PERSONA, "fact", "piano in final scene reprise", importance=5)
    assert store.recall(PERSONA, "piano", limit=9)[0]["id"] == important["id"]
    assert store.recall(PERSONA, "piano", limit=8)[0]["id"] == important["id"]


def test_large_recall_bounds_rows_and_skips_vector_decoding_without_query(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Use one transaction for 20,000 real memories and FTS rows, not 20,000 commits.
    with closing(store.db.connect()) as conn, conn:
        conn.execute(
            """WITH RECURSIVE seq(n) AS (
                VALUES(1) UNION ALL SELECT n + 1 FROM seq WHERE n < 20000
            )
            INSERT INTO memories(id, persona_id, kind, summary, media_ref_key, importance, embedding_json)
            SELECT CAST(n AS TEXT), ?, 'fact',
                   CASE WHEN n = 1 THEN 'needle' WHEN n % 10 = 0 THEN 'crowd' ELSE 'other' END,
                   CASE WHEN n = 2 THEN 'movie' END,
                   CASE WHEN n IN (1, 2, 20000) THEN 1 WHEN n = 3 THEN 5 ELSE 3 END,
                   CASE WHEN n = 20000 THEN '[1,0]' ELSE '[0,1]' END
            FROM seq""", (PERSONA,),
        )
        conn.execute(
            """INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens)
            SELECT id, persona_id, summary, detail, search_tokens FROM memories"""
        )

    # Count actual SQLite rows crossing into Python instead of timing a shared CI host.
    rows = decodes = 0
    loads = json.loads

    def count_loads(*args, **kwargs):
        nonlocal decodes
        decodes += 1
        return loads(*args, **kwargs)

    def count_rows(cursor, row):
        nonlocal rows
        rows += 1
        return sqlite3.Row(cursor, row)

    class CountingDatabase(Database):
        def connect(self):
            conn = super().connect()
            conn.row_factory = count_rows
            return conn

    reader = MemoryStore(CountingDatabase(store.db.db_path))
    monkeypatch.setattr(json, "loads", count_loads)
    for query, key, expected in [("needle", None, "1"), ("crowd", "movie", "2"), ("", None, "3")]:
        rows = 0
        hits = reader.recall(PERSONA, query, media_ref_key=key)
        assert len(hits) == 8 and hits[0]["id"] == expected
        assert rows <= 256
        assert decodes == 0

    rows = 0
    hits = reader.recall(PERSONA, "", query_embedding=[1, 0])
    assert hits[0]["id"] == "20000"
    assert rows <= 256 and 0 < decodes <= 256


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
    assert state["newly_unlocked"] == []
    remember_until(50)
    state = bond.record_watch_progress(PERSONA, added_minutes=420)
    assert state["bond_stage"] == "close_friend"
    assert [m["code"] for m in state["milestones"]] == ["first_memory"]
    state = bond.record_watch_progress(PERSONA, completed_delta=2)
    assert [m["code"] for m in state["newly_unlocked"]] == ["first_watch_complete"]
    state = bond.record_watch_progress(PERSONA, completed_delta=1)
    assert [m["code"] for m in state["newly_unlocked"]] == ["three_titles_buddy"]
    assert bond.record_watch_progress(PERSONA, completed_delta=6)["newly_unlocked"] == []
    state = bond.record_watch_progress(PERSONA, completed_delta=1)
    assert [m["code"] for m in state["newly_unlocked"]] == ["ten_titles_friend"]
    remember_until(119)
    assert bond.record_watch_progress(PERSONA, added_minutes=900)["bond_stage"] == "close_friend"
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
    bond = BondEngine(store.db)
    state = bond.record_watch_progress(PERSONA, completed_delta=3)
    assert state["bond_stage"] == "acquaintance"
    assert {m["code"] for m in state["newly_unlocked"]} == {"first_watch_complete", "three_titles_buddy"}
    state = bond.record_watch_progress(PERSONA, completed_delta=7)
    assert state["bond_stage"] == "acquaintance"
    assert [m["code"] for m in state["newly_unlocked"]] == ["ten_titles_friend"]


def test_persona_crud_and_index_cleanup(client: TestClient) -> None:
    assert client.get(f"{API}/personas", headers={"Authorization": ""}).status_code == 401
    assert [row["id"] for row in client.get(f"{API}/personas").json()] == [
        PERSONA, "persona-male", "persona-pet"
    ]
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
    assert client.delete(f"{API}/personas/persona-male").is_success
    assert client.delete(f"{API}/personas/persona-pet").is_success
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


@pytest.mark.parametrize("invalid", [
    pytest.param({"supersede_ids": [None]}, id="null-supersede-id"),
    pytest.param({"memories": [{"summary": "线索", "supersede_ids": [None]}]}, id="bad-nested-id"),
    {"memories": [{"summary": None}]},
    {"taste_traits": [{"category": "unknown", "label": "bad"}]},
])
async def test_invalid_extraction_stays_pending_until_explicit_noop(
    store: MemoryStore, invalid: dict,
) -> None:
    store.append_message(PERSONA, "s", "user", "记得片尾吗？")
    llm = ScriptedLLM(json.dumps(invalid))
    worker = MemoryConsolidator(store.db, store, BondEngine(store.db), llm)
    assert (await worker.consolidate_messages(PERSONA, "s"))["added_count"] == 0
    assert len(store.list_messages(PERSONA, "s", unconsolidated_only=True)) == 1
    llm.reply = json.dumps({"memories": [], "taste_traits": [], "supersede_ids": []})
    assert (await worker.consolidate_messages(PERSONA, "s"))["added_count"] == 0
    assert not store.list_messages(PERSONA, "s", unconsolidated_only=True)
    assert not store.list_memories(PERSONA) and not store.list_taste_traits(PERSONA)


async def test_correction_targets_do_not_shift_when_first_record_is_invalid(store: MemoryStore) -> None:
    old = store.add_memory(PERSONA, "fact", "原始线索")
    left = store.add_memory(PERSONA, "fact", "老片名")
    right = store.add_memory(PERSONA, "fact", "旧导演")
    store.append_message(PERSONA, "s", "user", "片名和导演都记错了")
    llm = ScriptedLLM(json.dumps({
        "supersede_ids": [old["id"]],
        "memories": [
            {"summary": None},
            {"summary": "不相关的观影记录"},
            {"summary": "新片名", "supersedes": [left["id"]]},
            {"summary": "新导演", "supersede_ids": [right["id"], right["id"], "missing"]},
        ],
    }))
    worker = MemoryConsolidator(store.db, store, BondEngine(store.db), llm)
    result = await worker.consolidate_messages(PERSONA, "s")
    assert store.get_memory(old["id"])["superseded_by"] is None
    assert (result["added_count"], result["superseded_count"]) == (3, 2)
    active = {m["summary"]: m["id"] for m in store.list_memories(PERSONA)}
    assert store.get_memory(left["id"])["superseded_by"] == active["新片名"]
    assert store.get_memory(right["id"])["superseded_by"] == active["新导演"]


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
            {"kind": "fact", "summary": "新线索", "importance": 4},
            {"kind": "not-a-kind", "summary": "无效"},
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
    assert sorted(indexed_ids(store)) == sorted([foreign["id"], active["id"]])
    assert store.list_memories(PERSONA, query="旧线", include_superseded=True)[0]["id"] == old["id"]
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
    # Even a real ID is not an actionable correction without a replacement.
    assert len(store.list_messages(PERSONA, "s", unconsolidated_only=True)) == 1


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


def test_append_message_validates_watch_session_ownership(client: TestClient) -> None:
    store = client.app.state.memory_store
    with closing(client.app.state.db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO watch_sessions(id, persona_id, client_type, media_ref_json) VALUES (?, ?, ?, ?)",
            ("owned-watch", PERSONA, "web_local", "{}"),
        )
    other = client.post(f"{API}/personas", json={"name": "Other"}).json()["id"]
    with closing(client.app.state.db.connect()) as conn, conn:
        conn.execute(
            "INSERT INTO watch_sessions(id, persona_id, client_type, media_ref_json) VALUES (?, ?, ?, ?)",
            ("other-watch", other, "web_local", "{}"),
        )
    assert store.append_message(PERSONA, "s", "user", "ok", watch_session_id="owned-watch")["watch_session_id"] == "owned-watch"
    for invalid in ("other-watch", "missing-watch"):
        with pytest.raises(ValueError):
            store.append_message(PERSONA, "s", "user", "bad", watch_session_id=invalid)

def test_tokenizer_folds_latin_diacritics_without_breaking_cjk() -> None:
    assert build_search_tokens("Amélie Café") == "amelie cafe"
    assert build_search_tokens("が") == "が"
    assert build_search_tokens("한글") == "한글"


def test_historical_search_matches_accented_latin_consistently(store: MemoryStore) -> None:
    first = store.add_memory(PERSONA, "episodic", "Amélie", "第一遍观影")
    second = store.add_memory(PERSONA, "episodic", "Amélie", "二刷笔记")
    store.supersede(first["id"], second["id"])
    active = store.list_memories(PERSONA, query="amelie", include_superseded=False)
    history = store.list_memories(PERSONA, query="amelie", include_superseded=True)
    assert [m["id"] for m in active] == [second["id"]]
    assert {m["id"] for m in history} == {first["id"], second["id"]}
