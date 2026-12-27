"""Synthetic data and a fresh, migrated SQLite database per test."""

import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from pydantic import ValidationError

from app.cine.film_types import FilmEntry, FilmPack, FilmPoint, Work
from app.db.database import Database


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "film.sqlite3")
    database.initialize()
    return database


@pytest.fixture
def store(db):
    from app.cine.film_store import FilmStore

    return FilmStore(db)


def point(title="双城", year=2020, tmdb_id=None, *, media_type="tv", season=1, episode=1, pos=1000):
    work = Work(media_type=media_type, title=title, year=year, tmdb_id=tmdb_id)
    return FilmPoint(work=work, season=season, episode=episode, position_ms=pos)


def entry(text, *, topic="人物", **scope):
    return FilmEntry(topic=topic, text=text, source="合成来源", **point(**scope).model_dump())


def test_numbered_migration_applies_once(db):
    db.initialize()
    with closing(db.connect()) as conn:
        assert conn.execute(
            "SELECT count(*) FROM schema_migrations WHERE version = '007_film_notes.sql'"
        ).fetchone()[0] == 1


def test_import_deduplicates_within_and_across_packs_without_losing_remakes(store):
    original = entry("同名样本")
    remake = entry("同名样本", year=1990)
    general = FilmEntry(topic="海图", text="水深标记", source="示例甲")
    pack = FilmPack(entries=[original, original, remake, general, general])
    assert store.import_pack(pack) == 3
    assert store.import_pack(pack) == 0
    assert store.page("", 0)[1] == 3
    assert [n.work for n in store.search(point(), "同名样本")] == [original.work]
    assert [n.work for n in store.search(point(year=1990), "同名样本")] == [remake.work]


def test_import_failure_rolls_back_the_whole_pack(db, store):
    with closing(db.connect()) as conn:
        conn.execute("""
            CREATE TRIGGER fail_second BEFORE INSERT ON film_notes
            WHEN NEW.text = 'reject' BEGIN SELECT RAISE(ABORT, 'synthetic'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="synthetic"):
        store.import_pack(FilmPack(entries=[entry("first"), entry("reject")]))
    assert store.page("", 0) == ([], 0)
    assert store.import_pack(FilmPack(entries=[entry("first")])) == 1


def test_tmdb_wins_unless_year_or_type_conflicts_and_fallback_requires_title_and_year(store):
    store.import_pack(FilmPack(entries=[
        entry("编号匹配", title="别名", tmdb_id=10),
        entry("无年份", title="别名", year=None, tmdb_id=10),
        entry("无编号", title="Ａ  城"),
        entry("不同编号", title="A 城", tmdb_id=11),
        entry("不同年份", title="A 城", year=1990, tmdb_id=10),
        entry("不同类型", title="A 城", media_type="movie", tmdb_id=10),
        entry("不同全名", title="A 城西"),
    ]))
    notes = store.search(point("a 城", tmdb_id=10), "人物", limit=10)
    assert {n.text for n in notes} == {"编号匹配", "无年份", "无编号"}
    assert {n.text for n in store.search(point("A 城"), "人物")} == {"无编号", "不同编号"}
    assert store.search(point("A 城", year=None, tmdb_id=12), "人物") == []


def test_progress_is_inclusive_for_current_cue_and_all_prior_episodes_only(store):
    store.import_pack(FilmPack(entries=[
        entry("旧季", episode=8, pos=90000),
        entry("前集", season=2, episode=1, pos=90000),
        entry("本集", season=2, episode=2, pos=1000),
        entry("下集", season=2, episode=3, pos=0),
        entry("下季", season=3, pos=0),
    ]))
    assert store.remember(entry("未到时点", season=2, episode=2, pos=1001), "clue")
    here = point(season=2, episode=2, pos=1000)
    assert {n.text for n in store.search(here, "人物")} == {"旧季", "前集", "本集"}
    assert store.search(None, "人物") == []


def test_relevant_only_never_fills_results_with_unmatched_work_notes(store):
    store.import_pack(FilmPack(entries=[
        entry("旧城线索"),
        entry("旧港灯塔"),
        entry("未来灯塔", episode=3),
        FilmEntry(topic="灯塔", text="航海标记", source="合成"),
        FilmEntry(topic="植物", text="园艺常识", source="合成"),
    ]))
    here = point(episode=2)
    assert {n.text for n in store.search(here, "火山")} == {"旧城线索", "旧港灯塔"}
    for query in ("火山", "", "为什么"):
        assert store.search(here, query, relevant_only=True) == []
    hits = store.search(here, "灯塔", relevant_only=True)
    assert {n.text for n in hits} == {"旧港灯塔", "航海标记"}


def test_chinese_substrings_rank_prior_episode_and_only_relevant_general_material(store):
    general = FilmEntry(topic="航海灯塔信号", text="远岸指引", source="资料甲")
    unrelated = FilmEntry(topic="园艺", text="枝条分类", source="灯塔资料乙")
    store.import_pack(FilmPack(entries=[
        entry("早期灯塔标识", pos=5000), general, unrelated,
        *(entry(f"近处样本{i}", episode=2, pos=i) for i in range(40)),
    ]))
    query = "旧港灯塔用途"
    hits = store.search(point(episode=2), query, limit=2)
    assert {n.text for n in hits} == {"早期灯塔标识", "远岸指引"}
    assert [n.text for n in store.search(None, query)] == ["远岸指引"]
    assert [n.text for n in store.search(None, "远岸")] == ["远岸指引"]
    assert store.search(None, "无关") == store.search(None, "") == []
    assert store.search(point(), query, limit=0) == []
    assert len(store.search(point(episode=2), query)) == 5


def test_auto_revisits_cannot_restore_edited_or_deleted_evidence(db, store):
    recorded = entry("初始样本", tmdb_id=8)
    revisit = entry("另一种描述", title="同一作品别名", tmdb_id=8)
    assert store.remember(recorded, "clue")
    assert not store.remember(revisit, "extract")
    note = store.page("", 0)[0][0]
    assert note.kind == "clue" and re.fullmatch(r"[A-Za-z0-9_-]+", note.id)
    with pytest.raises(ValidationError):
        store.correct(note.id, "x" * 321)
    assert store.page("", 0)[0] == [note]
    edited = store.correct(note.id, "人工修正")
    assert edited == note.model_copy(update={"kind": "edited", "text": "人工修正"})
    assert not store.remember(entry("缺少编号"), "extract")
    assert store.page("人工修正", 0) == ([edited], 1)
    assert store.delete(note.id) and not store.delete(note.id)
    assert store.correct(note.id, "修改") is None
    assert not type(store)(db).remember(revisit, "clue")
    assert store.page("", 0) == ([], 0) and store.search(point(), "人工修正") == []
    assert store.remember(entry("其他版本", tmdb_id=9), "clue")


def test_auto_fragments_are_bounded_by_episode_and_always_scoped(store):
    assert not store.remember(FilmEntry(topic="通识", text="样本", source="合成"), "extract")
    assert not store.remember(entry("非自动类型"), "pack")
    added = [store.remember(entry(f"样本{i}", pos=i), "clue") for i in range(15)]
    assert sum(added) == 12
    assert store.remember(entry("独立配额", pos=0, episode=2), "extract")
    assert store.remember(entry("另一个版本", pos=0, year=1990), "extract")


def test_concurrent_revisits_save_only_one_fragment(store):
    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(lambda kind: store.remember(entry(kind), kind), ["extract", "clue"]))
    assert sum(outcomes) == store.page("", 0)[1] == 1


def test_page_includes_all_kinds_stable_offsets_and_literal_filters(store):
    assert store.import_pack(FilmPack(entries=[entry(f"样本{i}") for i in range(30)])) == 30
    assert store.remember(entry("A%_", pos=1), "extract")
    assert store.remember(entry("B", pos=2), "clue")
    first, total = store.page("双城", 0)
    rest, rest_total = store.page("双城", 30)
    assert total == rest_total == 32 and len(first) == 30 and len(rest) == 2
    assert len({n.id for n in first + rest}) == 32
    assert {n.kind for n in first + rest} == {"clue", "extract", "pack"}
    assert store.page("人物", 35) == ([], 32)
    assert store.page("合成来源", 0)[1] == 32
    assert [n.text for n in store.page("a%_", 0)[0]] == ["A%_"]


def test_model_persists_independently_of_notes(db, store):
    assert store.model() == ""
    store.set_model("local-tag")
    db.initialize()
    reopened = type(store)(db)
    assert reopened.model() == "local-tag" and reopened.page("", 0) == ([], 0)
    reopened.set_model("")
    assert store.model() == ""
