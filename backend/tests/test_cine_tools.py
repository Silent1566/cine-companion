from pathlib import Path
import json
import pytest
from app.cine.adapters import CineCatalogService
from app.cine.recommender import CineRecommender
from app.db.database import Database
from app.memory.store import MemoryStore
from app.schemas.common import MediaRef


@pytest.fixture(autouse=True)
def no_tmdb_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TMDB_API_KEY", raising=False)


class BrokenTmdb:
    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        raise RuntimeError("tmdb timeout")


class FakeDouban:
    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        return [{
            "media_key": "douban:movie:1292052", "media_type": "movie",
            "title": "肖申克的救赎", "year": 1994, "douban_id": "1292052",
            "external_ratings": {"douban": 9.7},
        }]


class FakeRatingLLM:
    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        return json.dumps({
            "companion_score": 9.2,
            "companion_note": "比你上次给8.5分的越狱剧更有后劲，节奏稳。",
        }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_search_degrades_gracefully_and_rating_produces_three_way_view(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = MemoryStore(db)
    catalog = CineCatalogService(db, tmdb=BrokenTmdb(), douban=FakeDouban())
    results = await catalog.search("肖申克")
    assert len(results) == 1
    assert results[0]["external_ratings"]["douban"] == 9.7

    rec = CineRecommender(db, store, catalog, FakeRatingLLM())
    media = MediaRef(media_key="douban:movie:1292052", media_type="movie", title="肖申克的救赎", year=1994, douban_id="1292052")
    catalog.upsert_media_status(media, "watched", external_ratings={"douban": 9.7, "imdb": 9.3})
    card = await rec.submit_rating("persona-default", media, user_score=9.5, user_note="经典耐看")
    assert catalog.get_media(media.media_key)["watch_status"] == "watched"
    assert card["user_score"] == 9.5
    assert card["companion_score"] == 9.2
    assert card["external_ratings"]["douban"] == 9.7


PERSONA = "persona-default"
SHOW = MediaRef(media_key="tmdb:tv:1399", media_type="tv", title="权力的游戏", year=2011, tmdb_id=1399)
FILM = MediaRef(media_key="tmdb:movie:278", media_type="movie", title="肖申克的救赎", year=1994, tmdb_id=278)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "cine.db")
    database.initialize()
    return database


class Results:
    def __init__(self, *items):
        self.items = items

    async def search(self, query, media_type=None):
        return list(self.items)


class Chat:
    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    async def complete(self, slot, messages, json_mode=False):
        self.requests.append((slot, json_mode, "\n".join(m["content"] for m in messages)))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


async def test_tmdb_survives_douban_failure_then_local_search_handles_total_outage(db):
    item = FILM.model_dump() | {"original_title": "The Shawshank Redemption", "external_ratings": {"tmdb": 8.7}}
    catalog = CineCatalogService(db, Results(item), BrokenTmdb())
    found = await catalog.search("肖申克", "movie")
    assert [row["media_key"] for row in found] == [FILM.media_key]
    offline = CineCatalogService(db, BrokenTmdb(), BrokenTmdb())
    assert await offline.search("shawshank") == found
    assert await offline.search("肖申克", "tv") == []
    assert await CineCatalogService(db).search("肖申克") == found


async def test_search_unifies_ids_and_scores_without_resetting_saved_status_or_metadata(db):
    tmdb = Results(FILM.model_dump() | {"external_ratings": {"tmdb": 8.7}},
                   FILM.model_dump() | {"external_ratings": {"other": 8}})
    catalog = CineCatalogService(db, tmdb, FakeDouban())
    catalog.upsert_media_status(FILM, "watchlist", {"imdb": 9.3}, "cover", ["剧情"])
    [item] = await catalog.search("肖申克")
    assert item["external_ratings"] == {"imdb": 9.3, "douban": 9.7, "tmdb": 8.7, "other": 8}
    assert (item["tmdb_id"], item["douban_id"]) == (278, "1292052")
    assert (item["watch_status"], item["genres"], item["poster_url"]) == ("watchlist", ["剧情"], "cover")
    assert catalog.list_media("watchlist") == [item]
    assert catalog.list_media("watched") == []
    updated = catalog.upsert_media_status(FILM, "watched", {"imdb": 9.4})
    assert updated["external_ratings"] == {**item["external_ratings"], "imdb": 9.4}
    assert updated["douban_id"] == "1292052"
    [found] = await CineCatalogService(db, douban=FakeDouban()).search("肖申克")
    assert {key: value for key, value in found.items() if key != "updated_at"} == {
        key: value for key, value in updated.items() if key != "updated_at"
    }
    assert found["updated_at"] >= updated["updated_at"]
    with pytest.raises(ValueError):
        catalog.upsert_media_status(FILM, "unknown")


async def test_episode_and_whole_ratings_upsert_separately_and_feed_taste(db):
    store, catalog = MemoryStore(db), CineCatalogService(db)
    catalog.upsert_media_status(SHOW, "watching", {"douban": 9.5}, genres=["奇幻"])
    rec = CineRecommender(db, store, catalog, FakeRatingLLM())
    first = await rec.submit_rating(PERSONA, SHOW, 8.0, "还不错", 1, 4)
    episode = SHOW.model_copy(update={"season": 1, "episode": 4})
    card = await rec.submit_rating(PERSONA, episode, 10, "太精彩了")
    assert card["id"] == first["id"] and card["created_at"] == first["created_at"]
    assert (card["season"], card["episode"], card["user_score"], card["user_note"]) == (1, 4, 10, "太精彩了")
    assert card["companion_note"] == "比你上次给8.5分的越狱剧更有后劲，节奏稳。"
    assert card["media_ref"]["title"] == SHOW.title and card["external_ratings"] == {"douban": 9.5}
    assert rec.list_ratings(PERSONA, SHOW.media_key) == [card]
    assert catalog.get_media(SHOW.media_key)["watch_status"] == "watching"
    await rec.submit_rating(PERSONA, SHOW, 4, season=1, episode=5)
    whole = await rec.submit_rating(PERSONA, SHOW, 6)
    assert (await rec.submit_rating(PERSONA, SHOW, 7))["id"] == whole["id"]
    assert len(rec.list_ratings(media_key=SHOW.media_key)) == 3
    assert {(t["category"], t["label"], t["evidence_count"]) for t in store.list_taste_traits(PERSONA)} == {
        ("genre_like", "奇幻", 1), ("genre_dislike", "奇幻", 1),
    }
    catalog.upsert_media_status(SHOW, "watched", {"imdb": 9.2})
    assert rec.list_ratings(limit=1)[0]["external_ratings"] == {"douban": 9.5, "imdb": 9.2}


async def test_invalid_score_and_unknown_persona_have_no_side_effects(db):
    catalog = CineCatalogService(db)
    rec = CineRecommender(db, MemoryStore(db), catalog, FakeRatingLLM())
    for score in (-0.5, 10.5, 8.2, 10**5000, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            await rec.submit_rating(PERSONA, SHOW, score)
    with pytest.raises(ValueError):
        await rec.submit_rating("missing", SHOW, 5)
    assert catalog.list_media() == [] and rec.list_ratings() == []


@pytest.mark.parametrize("reply,expected", [
    ("broken json", None), ("[]", None), (ValueError("unconfigured"), None),
    ('{"companion_score":"nan"}', None), ('{"companion_score":15}', 10), ('{"companion_score":-1}', 0),
])
async def test_companion_failure_or_out_of_range_preserves_user_rating(db, reply, expected):
    catalog = CineCatalogService(db)
    rec = CineRecommender(db, MemoryStore(db), catalog, Chat(reply))
    card = await rec.submit_rating(PERSONA, FILM, 0, "不喜欢")
    assert card["companion_score"] == expected and card["user_score"] == 0
    assert card["user_note"] == "不喜欢" and card["title"] == FILM.title
    assert rec.list_ratings(persona_id=PERSONA) == [card]
    assert catalog.get_media(FILM.media_key) is not None


from urllib.parse import parse_qs, urlparse

import httpx
from app.cine.adapters import DoubanAdapter, TmdbAdapter
from app.llm.router import ModelRouter, SlotConfig


@pytest.mark.asyncio
async def test_tmdb_search_uses_configured_slot_and_maps_movie_and_tv_results(db):
    router = ModelRouter(db, Settings(data_dir=db.db_path.parent))
    router.upsert_slot(SlotConfig("tmdb", "tmdb", "https://metadata.test/3", api_key="tmdb-secret"))
    requests = []

    def respond(request):
        requests.append(request)
        path = request.url.path.rsplit("/", 1)[-1]
        if path == "movie":
            return httpx.Response(200, json={"results": [{"id": 278, "title": "肖申克的救赎",
                "original_title": "The Shawshank Redemption", "release_date": "1994-09-23",
                "poster_path": "/poster.jpg", "genre_ids": [18], "vote_average": 8.7}]})
        return httpx.Response(200, json={"results": [{"id": 1399, "name": "权力的游戏",
            "original_name": "Game of Thrones", "first_air_date": "2011-04-17",
            "media_type": "tv", "vote_average": 0}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = TmdbAdapter(router, client)
        [movie] = await adapter.search("肖申克", "movie")
        [show] = await adapter.search("game", None)
        [tv] = await adapter.search("game", "tv")
    assert (movie["media_key"], movie["original_title"], movie["year"]) == (
        "tmdb:movie:278", "The Shawshank Redemption", 1994)
    assert (movie["poster_url"], movie["genres"], movie["external_ratings"]) == (
        "https://image.tmdb.org/t/p/w500/poster.jpg", [18], {"tmdb": 8.7})
    assert (show["media_key"], show["media_type"], show["title"], show["year"]) == (
        "tmdb:tv:1399", "tv", "权力的游戏", 2011)
    assert show["external_ratings"] == {"tmdb": 0.0}
    assert [r.url.path for r in requests] == ["/3/search/movie", "/3/search/multi", "/3/search/tv"]
    assert tv == show
    assert requests[0].url.params["api_key"] == "tmdb-secret"
    assert requests[0].extensions["timeout"]["read"] == 8.0


@pytest.mark.asyncio
async def test_douban_public_search_uses_injected_http_and_maps_ratings(db):
    router = ModelRouter(db, Settings(data_dir=db.db_path.parent))
    router.upsert_slot(SlotConfig("douban", "douban", "https://douban.test"))
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=[{"id": "1292052", "type": "movie",
            "title": "肖申克的救赎", "year": "1994", "sub_title": "The Shawshank Redemption",
            "cover": "https://images.test/cover.jpg", "rating": {"average": 9.7}}])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        adapter = DoubanAdapter(router, client)
        [movie] = await adapter.search("肖申克", "movie")
        assert await adapter.search("肖申克", "movie") == [movie]
    assert (movie["media_key"], movie["douban_id"], movie["year"]) == (
        "douban:movie:1292052", "1292052", 1994)
    assert movie["external_ratings"] == {"douban": 9.7}
    assert requests[0].url.path == "/j/subject_suggest"
    assert [parse_qs(urlparse(str(request.url)).query)["q"] for request in requests] == [["肖申克"], ["肖申克"]]
    assert "CineCompanion" in requests[0].headers["user-agent"]


@pytest.mark.asyncio
async def test_unconfigured_metadata_adapters_return_no_results(db):
    router = ModelRouter(db, Settings(data_dir=db.db_path.parent))
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=[])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await TmdbAdapter(router, client).search("offline") == []
        assert await DoubanAdapter(router, client).search("offline") == []
    assert len(requests) == 1 and requests[0].url.path == "/j/subject_suggest"


@pytest.mark.asyncio
async def test_tmdb_uses_environment_key_without_external_network(db, monkeypatch):
    monkeypatch.setenv("TMDB_API_KEY", "environment-key")
    router = ModelRouter(db, Settings(data_dir=db.db_path.parent))
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"results": [{"id": 550, "title": "搏击俱乐部",
            "release_date": "1999-10-15", "vote_average": 8.4}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        [item] = await TmdbAdapter(router, client).search("搏击俱乐部", "movie")
    assert item["media_key"] == "tmdb:movie:550" and item["external_ratings"] == {"tmdb": 8.4}
    assert requests[0].url.params["api_key"] == "environment-key"


from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_recommendation_excludes_watched_and_dropped_while_using_taste_and_recent_ratings(db):
    catalog = CineCatalogService(db, Results(
        {"media_key":"tmdb:movie:1", "media_type":"movie", "title":"Already Watched", "year":2001},
        {"media_key":"tmdb:movie:2", "media_type":"movie", "title":"Dropped Film", "year":2002},
        {"media_key":"tmdb:movie:3", "media_type":"movie", "title":"Fresh Film", "year":2020, "genres":["悬疑"],
         "external_ratings":{"douban":8.8}},
    ))
    watched = MediaRef(media_key="tmdb:movie:1", media_type="movie", title="Already Watched")
    dropped = MediaRef(media_key="tmdb:movie:2", media_type="movie", title="Dropped Film")
    catalog.upsert_media_status(watched, "watched")
    catalog.upsert_media_status(dropped, "dropped")
    store = MemoryStore(db)
    store.upsert_taste_trait(PERSONA, "genre_like", "悬疑", 0.9, 3)
    store.upsert_taste_trait(PERSONA, "mood_pref", "节奏紧凑", 0.8, 2)
    catalog.upsert_media_status(FILM, "watched", genres=["剧情"])
    await CineRecommender(db, store, catalog, FakeRatingLLM()).submit_rating(PERSONA, FILM, 9)
    model = Chat(json.dumps({"recommendations": [{"media_key": "tmdb:movie:1", "title": "bad watched"},
        {"media_key": "tmdb:movie:3", "reason": "悬疑粉会喜欢", "comparison": "比肖申克更紧张",
         "caution": "气氛偏紧张"}]}, ensure_ascii=False))
    cards = await CineRecommender(db, store, catalog, model).recommend(PERSONA, "悬疑片", 5)
    assert [card["media_key"] for card in cards] == ["tmdb:movie:3"]
    assert cards[0]["external_ratings"] == {"douban": 8.8}
    assert "悬疑" in model.requests[0][2] and "肖申克的救赎" in model.requests[0][2]
    assert "watched" in model.requests[0][2] and "Dropped Film" in model.requests[0][2]
    assert model.requests[0][:2] == ("chat", True)


@pytest.mark.asyncio
async def test_recommendation_malformed_llm_falls_back_to_unwatched_candidates(db):
    catalog = CineCatalogService(db, Results(
        {"media_key":"tmdb:movie:2", "media_type":"movie", "title":"Fresh pick", "year":2024},
    ))
    cards = await CineRecommender(db, MemoryStore(db), catalog, Chat("not json")).recommend(PERSONA, "mystery")
    assert [card["title"] for card in cards] == ["Fresh pick"]
    catalog.upsert_media_status(
        MediaRef(media_key="tmdb:movie:2", media_type="movie", title="Fresh pick"), "dropped")
    assert await CineRecommender(db, MemoryStore(db), catalog, Chat(ValueError())).recommend(PERSONA, "mystery") == []


def test_cine_rest_routes_auth_and_colon_media_keys(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, api_token="abc"))
    app.state.cine_catalog = CineCatalogService(app.state.db, Results(
        {"media_key":"tmdb:movie:278", "media_type":"movie", "title":"film", "tmdb_id":278}))
    app.state.cine_recommender = CineRecommender(
        app.state.db, app.state.memory_store, app.state.cine_catalog, Chat(ValueError("not configured")))
    with TestClient(app) as client:
        url = "/api/v1/cine/media/tmdb%3Amovie%3A278"
        assert client.get("/api/v1/cine/media").status_code == 401
        headers = {"Authorization": "Bearer abc"}
        assert client.get("/api/v1/cine/search", params={"q": "film"}, headers=headers).status_code == 200
        assert client.post("/api/v1/cine/recommend", json={"persona_id": PERSONA, "mood_prompt": "mystery"}, headers=headers).status_code == 200
        body = {"media_key":"tmdb:movie:278", "media_type":"movie", "title":"film", "tmdb_id":278,
                "watch_status":"watchlist", "external_ratings":{"imdb":8.4}, "genres":["Mystery"]}
        saved = client.put(url, json=body, headers=headers)
        assert saved.status_code == 200 and saved.json()["watch_status"] == "watchlist"
        assert client.get(url, headers=headers).json()["external_ratings"] == {"imdb":8.4}
        assert client.get("/api/v1/cine/media", headers=headers).json()[0]["media_key"] == "tmdb:movie:278"
        assert client.post("/api/v1/cine/ratings", json={"persona_id":PERSONA, "media_ref":{
            "media_key":"tmdb:movie:278", "media_type":"movie", "title":"film"}, "user_score":8.5}, headers=headers).status_code == 200
        assert len(client.get("/api/v1/cine/ratings", headers=headers).json()) == 1
        assert client.get("/api/v1/cine/ratings", params={"persona_id": PERSONA}, headers=headers).status_code == 200
        assert client.get("/api/v1/cine/media/tmdb%3Amovie%3Amissing", headers=headers).status_code == 404
        assert client.post("/api/v1/cine/ratings", json={"persona_id":PERSONA, "media_ref":{
            "media_key":"tmdb:movie:278", "media_type":"movie", "title":"film"}, "user_score":11}, headers=headers).status_code == 422
        assert client.get("/api/v1/cine/search", headers=headers).status_code == 422


@pytest.mark.asyncio
async def test_rating_with_second_provider_key_uses_canonical_media_row(db):
    catalog = CineCatalogService(db)
    catalog.upsert_media_status(FILM, "watching", {"tmdb": 8.7})
    alias = MediaRef(media_key="douban:movie:278", media_type="movie", title=FILM.title,
                     year=FILM.year, douban_id="1292052")
    rec = CineRecommender(db, MemoryStore(db), catalog, FakeRatingLLM())
    card = await rec.submit_rating(PERSONA, alias, 8.5, "两边的身份应汇合")
    assert card["media_key"] == FILM.media_key
    assert card["external_ratings"] == {"tmdb": 8.7}
    assert catalog.get_media(FILM.media_key)["watch_status"] == "watching"
    assert len(catalog.list_media()) == 1 and len(rec.list_ratings()) == 1


def test_catalog_keeps_movie_and_tv_identities_separate(db):
    catalog = CineCatalogService(db)
    movie = MediaRef(media_key="tmdb:movie:900", media_type="movie", title="同名作品", year=2020)
    show = MediaRef(media_key="tmdb:tv:901", media_type="tv", title="同名作品", year=2020)
    catalog.upsert_media_status(movie, "watched")
    catalog.upsert_media_status(show, "watchlist")
    assert {item["media_key"] for item in catalog.list_media()} == {movie.media_key, show.media_key}
    assert catalog.get_media(movie.media_key)["media_type"] == "movie"
    assert catalog.get_media(show.media_key)["media_type"] == "tv"


def test_all_cine_routes_enforce_exact_bearer_auth(tmp_path):
    application = create_app(Settings(data_dir=tmp_path, api_token="cine-secret"))
    calls = [
        ("get", "/api/v1/cine/search?q=film"), ("post", "/api/v1/cine/recommend"),
        ("get", "/api/v1/cine/media"), ("get", "/api/v1/cine/media/tmdb:movie:123"),
        ("put", "/api/v1/cine/media/tmdb:movie:123"), ("get", "/api/v1/cine/ratings"),
        ("post", "/api/v1/cine/ratings"),
    ]
    with TestClient(application) as client:
        for method, path in calls:
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "bearer cine-secret"}):
                response = client.request(method.upper(), path, headers=headers)
                assert response.status_code == 401
                assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("status", ["watched", "dropped"])
async def test_recommendation_excludes_alternate_provider_title_when_saved_year_unknown(db, status):
    catalog = CineCatalogService(db, Results({"media_key": "douban:movie:1292052",
        "title": FILM.title, "media_type": "movie", "year": 1994}))
    catalog.upsert_media_status(FILM.model_copy(update={"year": None}), status)
    engine = CineRecommender(db, MemoryStore(db), catalog, Chat('{"recommendations":[]}'))
    assert await engine.recommend(PERSONA, "经典") == []


async def test_recommendation_rechecks_status_changed_while_llm_was_running(db):
    catalog = CineCatalogService(db, Results(FILM.model_dump()))

    class ChangedStatusLLM:
        async def complete(self, slot, messages, json_mode=False):
            catalog.upsert_media_status(FILM, "dropped")
            return json.dumps({"recommendations": [{"media_key": FILM.media_key}]})

    engine = CineRecommender(db, MemoryStore(db), catalog, ChangedStatusLLM())
    assert await engine.recommend(PERSONA, "经典") == []


async def test_rescoring_existing_rating_updates_taste_without_duplicate_evidence(db):
    catalog, store = CineCatalogService(db), MemoryStore(db)
    catalog.upsert_media_status(SHOW, "watching", genres=["悬疑"])
    engine = CineRecommender(db, store, catalog, FakeRatingLLM())
    first = await engine.submit_rating(PERSONA, SHOW, 6)
    updated = await engine.submit_rating(PERSONA, SHOW, 9)
    assert updated["id"] == first["id"]
    assert {(t["category"], t["label"], t["evidence_count"]) for t in store.list_taste_traits(PERSONA)} == {
        ("genre_like", "悬疑", 1)}
    await engine.submit_rating(PERSONA, SHOW, 9.5)
    assert store.list_taste_traits(PERSONA)[0]["evidence_count"] == 1
    await engine.submit_rating(PERSONA, SHOW, 3)
    active = [t for t in store.list_taste_traits(PERSONA) if t["evidence_count"]]
    assert [(t["category"], t["label"], t["evidence_count"]) for t in active] == [("genre_dislike", "悬疑", 1)]


@pytest.mark.parametrize("adapter_class,slot,body", [
    (TmdbAdapter, "tmdb", {"results": [{"id": 1, "title": "Bad score", "vote_average": "NaN"}]}),
    (DoubanAdapter, "douban", [{"id": "1", "type": "movie", "title": "Bad score", "rating": "Infinity"}]),
])
async def test_metadata_ignores_nonfinite_source_scores(db, adapter_class, slot, body):
    router = ModelRouter(db, Settings(data_dir=db.db_path.parent))
    router.upsert_slot(SlotConfig(slot, slot, "https://mock.test/3", api_key="key"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body))) as client:
        [item] = await adapter_class(router, client).search("bad", "movie")
    assert item.get("external_ratings", {}) == {}
    assert json.dumps(item, allow_nan=False)


def test_rest_media_update_rejects_invalid_source_ref_without_crashing(tmp_path):
    application = create_app(Settings(data_dir=tmp_path, api_token=None))
    with TestClient(application, raise_server_exceptions=False) as client:
        response = client.put("/api/v1/cine/media/tmdb:tv:1", json={
            "media_key": "tmdb:tv:1", "media_type": "tv", "title": "Series",
            "watch_status": "watching", "source_ref": {"site_key": "some-site"},
        })
        assert response.status_code == 422


def test_cine_rest_filters_unknown_personas_and_invalid_requests(tmp_path):
    application = create_app(Settings(data_dir=tmp_path, api_token=None))
    application.state.cine_catalog = CineCatalogService(application.state.db)
    application.state.cine_recommender = CineRecommender(
        application.state.db, application.state.memory_store, application.state.cine_catalog, FakeRatingLLM())
    with TestClient(application) as client:
        assert client.post("/api/v1/cine/recommend", json={
            "persona_id": "missing", "mood_prompt": "mystery"}).status_code == 404
        assert client.post("/api/v1/cine/ratings", json={
            "persona_id": "missing", "media_ref": FILM.model_dump(), "user_score": 8}).status_code == 404
        for params in ({"watch_status": "bad"}, {"limit": 0}, {"limit": 1001}):
            assert client.get("/api/v1/cine/media", params=params).status_code == 422
        assert client.get("/api/v1/cine/search", params={"q": "movie", "media_type": "person"}).status_code == 422
        assert client.get("/api/v1/cine/media/missing").status_code == 404
        assert client.get("/api/v1/cine/ratings", params={"media_key": FILM.media_key}).json() == []
        assert application.state.cine_catalog.list_media() == []
        assert client.post("/api/v1/cine/recommend", json={
            "persona_id": PERSONA, "mood_prompt": "mystery", "limit": 6}).status_code == 422


@pytest.mark.asyncio
async def test_source_ref_persists_through_media_search_and_three_way_rating(tmp_path):
    source_ref = {"site_key": "webhtv-local", "vod_id": "series-42"}
    app = create_app(Settings(data_dir=tmp_path, api_token="token"))
    app.state.cine_catalog = CineCatalogService(app.state.db, Results(FILM.model_dump()))
    app.state.cine_recommender = CineRecommender(
        app.state.db, app.state.memory_store, app.state.cine_catalog, FakeRatingLLM())
    headers = {"Authorization": "Bearer token"}
    url = "/api/v1/cine/media/tmdb:movie:278"
    with TestClient(app) as client:
        saved = client.put(url, headers=headers, json={
            **FILM.model_dump(), "watch_status": "watchlist", "source_ref": source_ref})
        assert saved.status_code == 200 and saved.json()["source_ref"] == source_ref
        assert client.get(url, headers=headers).json()["source_ref"] == source_ref
        updated = client.put(url, headers=headers, json={
            **FILM.model_dump(exclude={"source_ref"}), "watch_status": "watching"})
        assert updated.status_code == 200 and updated.json()["source_ref"] == source_ref
        assert client.get("/api/v1/cine/search", params={"q": FILM.title},
                          headers=headers).json()[0]["source_ref"] == source_ref
        rating = client.post("/api/v1/cine/ratings", headers=headers, json={
            "persona_id": PERSONA, "media_ref": FILM.model_dump() | {"source_ref": source_ref},
            "user_score": 8.5})
        assert rating.status_code == 200 and rating.json()["media_ref"]["source_ref"] == source_ref
        ratings = client.get("/api/v1/cine/ratings", params={"persona_id": PERSONA},
                             headers=headers)
        assert ratings.status_code == 200 and ratings.json()[0]["media_ref"]["source_ref"] == source_ref
        media = client.get("/api/v1/cine/media", headers=headers).json()[0]
        assert media["source_ref"] == source_ref
        assert "source_ref_json" not in media
        local = await CineCatalogService(app.state.db).search(FILM.title)
        assert local[0]["source_ref"] == source_ref
        replacement = {"site_key": "webhtv-android", "vod_id": "new-vod"}
        rewritten = client.put(url, headers=headers, json={
            **FILM.model_dump(), "watch_status": "watching", "source_ref": replacement})
        assert rewritten.json()["source_ref"] == replacement
        assert client.get(url, headers=headers).json()["source_ref"] == replacement
        preserved_rating = client.post("/api/v1/cine/ratings", headers=headers, json={
            "persona_id": PERSONA, "media_ref": FILM.model_dump(exclude={"source_ref"}),
            "user_score": 9})
        assert preserved_rating.json()["media_ref"]["source_ref"] == replacement
        assert client.get("/api/v1/cine/ratings", headers=headers).json()[0]["media_ref"]["source_ref"] == replacement
        new_rating = client.post("/api/v1/cine/ratings", headers=headers, json={
            "persona_id": PERSONA, "media_ref": SHOW.model_dump() | {"source_ref": source_ref},
            "user_score": 8})
        assert new_rating.json()["media_ref"]["source_ref"] == source_ref
        assert client.get("/api/v1/cine/media/" + SHOW.media_key, headers=headers).json()["source_ref"] == source_ref
    reopened = CineCatalogService(Database(tmp_path / "cine.db"))
    assert reopened.get_media(FILM.media_key)["source_ref"] == replacement


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [(-3, 1), (0, 1), (1, 1), (5, 5), (6, 5), (99, 5)])
@pytest.mark.parametrize("malformed", [False, True])
async def test_recommendation_limit_is_capped_to_five_cards(db, requested, expected, malformed):
    candidates = [{"media_key": f"tmdb:movie:{i}", "media_type": "movie",
                   "title": f"Movie {i}", "year": 2000 + i} for i in range(6)]
    reply = json.dumps({"recommendations": [{"media_key": item["media_key"]} for item in candidates]})
    llm = Chat("not JSON" if malformed else reply)
    catalog = CineCatalogService(db, Results(*candidates))
    recommender = CineRecommender(db, MemoryStore(db), catalog, llm)
    cards = await recommender.recommend(PERSONA, "mystery", limit=requested)
    assert len(cards) == expected
    assert json.loads(llm.requests[0][2].split("\n")[-1])["limit"] == expected


def test_source_ref_migration_upgrades_existing_catalog_and_is_idempotent(tmp_path):
    from contextlib import closing
    from app.db.database import MIGRATIONS

    database = Database(tmp_path / "legacy.db")
    with closing(database.connect()) as conn, conn:
        conn.executescript((MIGRATIONS / "001_initial.sql").read_text(encoding="utf-8"))
        conn.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY NOT NULL)")
        conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", ("001_initial.sql",))
        conn.execute("INSERT INTO media_items(media_key, media_type, title, year, watch_status) "
                     "VALUES (?, ?, ?, ?, ?)", (FILM.media_key, "movie", FILM.title, FILM.year, "watching"))
    database.initialize()
    catalog = CineCatalogService(database)
    assert catalog.get_media(FILM.media_key)["source_ref"] is None
    assert catalog.get_media(FILM.media_key)["watch_status"] == "watching"
    linked = MediaRef(**FILM.model_dump(exclude={"source_ref"}),
                      source_ref={"site_key": "legacy-site", "vod_id": "42"})
    catalog.upsert_media_status(linked, "watching")
    database.initialize()
    assert catalog.get_media(FILM.media_key)["source_ref"] == {"site_key": "legacy-site", "vod_id": "42"}
    with closing(database.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == len(list(MIGRATIONS.glob("*.sql")))
