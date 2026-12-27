import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.database import Database
from app.llm.capabilities import ModelAssociation, ModelTarget
from app.llm.openai_client import OpenAICompatClient
from app.llm.router import ModelRouter, SlotConfig, SlotNotConfigured
from app.main import create_app


@pytest.mark.asyncio
async def test_router_splits_slots_and_streams_openai_sse(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    router = ModelRouter(db, Settings(data_dir=tmp_path))
    router.upsert_slot(SlotConfig(
        slot="chat", provider="ollama",
        base_url="http://127.0.0.1:11434/v1", model="qwen2.5:7b",
        api_key="sk-local-secret-1234", options={"temperature": 0.7},
    ))
    redacted = {item["slot"]: item for item in router.list_redacted()}
    assert redacted["chat"]["api_key_masked"].endswith("1234")
    assert "sk-local-secret-1234" not in str(redacted)

    sse_body = (
        'data: {"choices":[{"delta":{"content":"这部片"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"节奏很紧"}}]}\n\n'
        'data: [DONE]\n\n'
    )
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=sse_body))
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = OpenAICompatClient(router, http_client=http_client)
        chunks = [c async for c in client.stream("chat", [{"role": "user", "content": "hi"}])]
    assert "".join(chunks) == "这部片节奏很紧"


@pytest.fixture(autouse=True)
def no_chat_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for prefix in ("OPENAI", "CINE_CHAT"):
        for field in ("BASE_URL", "MODEL", "API_KEY"):
            monkeypatch.delenv(f"{prefix}_{field}", raising=False)


@pytest.fixture
def router(tmp_path: Path) -> ModelRouter:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    return ModelRouter(db, Settings(data_dir=tmp_path))


def test_slot_updates_and_deletion_are_isolated(router: ModelRouter) -> None:
    chat = SlotConfig("chat", "ollama", "http://local/v1", "qwen", options={"stop": ["停"]})
    assert router.upsert_slot(chat) == chat
    router.upsert_slot(SlotConfig("tmdb", "tmdb", api_key="old-key"))
    router.upsert_slot(SlotConfig("tmdb", "tmdb", api_key="xyz"))
    assert router.get_slot("chat") == chat
    assert router.get_slot("tmdb").api_key == "xyz"
    redacted = {item["slot"]: item for item in router.list_redacted()}
    assert redacted["chat"]["api_key_masked"] == ""
    assert redacted["chat"]["has_api_key"] is False
    assert redacted["tmdb"]["api_key_masked"] == "****"
    assert redacted["tmdb"]["has_api_key"] is True
    assert "xyz" not in str(redacted)
    router.delete_slot("tmdb")
    with pytest.raises(ValueError, match="tmdb"):
        router.get_slot("tmdb")
    assert [row["slot"] for row in router.list_redacted()] == ["chat"]


@pytest.mark.parametrize("slot", ["memory", "vision"])
def test_explicit_slot_overrides_chat_fallback(router: ModelRouter, slot: str) -> None:
    chat = router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "chat-1"))
    if slot == "vision":
        with pytest.raises(SlotNotConfigured, match="vision"):
            router.get_slot(slot)
    else:
        assert router.get_slot(slot) == chat
    local = router.upsert_slot(SlotConfig(slot, "openai", "https://other.test/v1", "other"))
    assert router.get_slot(slot) == local
    with pytest.raises(ValueError, match="embedding"):
        router.get_slot("embedding")


def test_chat_association_is_explicit_and_reuses_one_saved_config(router: ModelRouter) -> None:
    chat = router.upsert_slot(SlotConfig(
        "chat", "openai", "https://api.example.test/v1", "vision-model", "secret",
        association=ModelAssociation(slots=("vision",), vision_consent=ModelTarget(
            provider="openai", base_url="https://api.example.test/v1", model="vision-model",
        )),
    ))
    vision = router.get_slot("vision")
    assert vision.slot == "vision"
    assert vision.provider == chat.provider and vision.base_url == chat.base_url
    assert vision.model == chat.model and vision.api_key == chat.api_key
    assert [row["slot"] for row in router.list_redacted()] == ["chat"]

    router.upsert_slot(SlotConfig("chat", "openai", "https://api.example.test/v1", "text-only"))
    with pytest.raises(SlotNotConfigured, match="vision"):
        router.get_slot("vision")


def test_explicit_vision_slot_still_overrides_chat_association(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig(
        "chat", "openai", "https://api.example.test/v1", "chat", "chat-key",
        association=ModelAssociation(slots=("vision",), vision_consent=ModelTarget(
            provider="openai", base_url="https://api.example.test/v1", model="chat",
        )),
    ))
    local = router.upsert_slot(SlotConfig("vision", "ollama", "http://local/v1", "local-vision"))
    assert router.get_slot("vision") == local


def test_remote_vision_association_requires_current_endpoint_consent(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig(
        "chat", "openai", "https://new.example.test/v1", "vision", "secret",
        association=ModelAssociation(slots=("vision",), vision_consent=ModelTarget(
            provider="openai", base_url="https://old.example.test/v1", model="vision",
        )),
    ))
    with pytest.raises(SlotNotConfigured, match="vision"):
        router.get_slot("vision")


def test_model_capabilities_report_known_and_unknown_models(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://127.0.0.1:11434/v1", "qwen3.5:4b"))
    known = router.list_redacted()[0]
    assert "vision" in known["capabilities"] and known["capability_source"] == "known"
    router.upsert_slot(SlotConfig("chat", "openai", "https://unknown.example/v1", "custom-model"))
    unknown = router.list_redacted()[0]
    assert unknown["capabilities"] == ["chat"] and unknown["capability_source"] == "unknown"


def test_chat_uses_database_then_cine_then_openai_environment(
    router: ModelRouter, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="chat"):
        router.get_slot("chat")
    for prefix, model in [("OPENAI", "remote"), ("CINE_CHAT", "local")]:
        monkeypatch.setenv(f"{prefix}_BASE_URL", f"https://{model}.test/v1")
        monkeypatch.setenv(f"{prefix}_MODEL", model)
        monkeypatch.setenv(f"{prefix}_API_KEY", f"{model}-example")
        cfg = router.get_slot("memory")
        assert cfg.base_url == f"https://{model}.test/v1"
        assert cfg.model == model
        assert cfg.api_key == f"{model}-example"
    saved = router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "db"))
    assert router.get_slot("chat") == saved


def test_rejects_unknown_slot(router: ModelRouter) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        router.upsert_slot(SlotConfig("unsupported", "openai"))


async def test_complete_uses_chat_for_memory_and_requests_json(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig(
        "chat", "openai", "https://model.test/v1/", "cine", "example-key",
        {"temperature": 0.2, "stream": True},
    ))
    messages = [{"role": "user", "content": "hello"}]

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url == "https://model.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer example-key"
        assert json.loads(request.content) == {
            "model": "cine", "messages": messages, "temperature": 0.2,
            "response_format": {"type": "json_object"}, "stream": False,
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = OpenAICompatClient(router, http)
        assert await client.complete("memory", messages, json_mode=True) == "{}"
        assert not http.is_closed


async def test_embed_skips_missing_slot_and_uses_configured_endpoint(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig("chat", "openai", "https://chat.test/v1", "cine", "chat-key"))

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url == "http://local/v1/embeddings"
        assert "authorization" not in request.headers
        assert json.loads(request.content) == {"model": "encode", "input": "电影"}
        return httpx.Response(200, json={"data": [{"embedding": [0.125, -0.75]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = OpenAICompatClient(router, http)
        assert await client.embed("电影") is None
        router.upsert_slot(SlotConfig("embedding", "ollama", "http://local/v1", "encode"))
        assert await client.embed("电影") == [0.125, -0.75]


@pytest.mark.parametrize("payload", ["null", "[]", "{}", "{\"choices\":[]}", "{\"choices\":[null]}", "{\"choices\":[{\"message\":[]}]}", "{\"choices\":[{\"message\":{\"content\":1}}]}"])
async def test_complete_rejects_malformed_provider_payloads(router: ModelRouter, payload) -> None:
    router.upsert_slot(SlotConfig("chat", "openai", "http://local/v1", "chat"))
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=payload)))
    async with http:
        with pytest.raises(RuntimeError, match="malformed completion payload"):
            await OpenAICompatClient(router, http).complete("chat", [])


@pytest.mark.parametrize("embedding", [None, "bad", [True], ["1"]])
async def test_embed_rejects_malformed_provider_payloads(router: ModelRouter, embedding) -> None:
    router.upsert_slot(SlotConfig("embedding", "openai", "http://local/v1", "embed"))
    payload = {"data": [{"embedding": embedding}]} if embedding is not None else {"data": [{ }]}
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload)))
    async with http:
        with pytest.raises(RuntimeError, match="malformed embedding payload"):
            await OpenAICompatClient(router, http).embed("x")


@pytest.mark.parametrize("chunk", [{}, {"choices": None}, {"choices": [{"delta": {"content": 1}}]}, {"choices": [{"delta": {"content": []}}]}])
async def test_stream_rejects_malformed_provider_chunks(router: ModelRouter, chunk) -> None:
    router.upsert_slot(SlotConfig("chat", "openai", "http://local/v1", "chat"))
    body = "data: " + json.dumps(chunk) + "\n\ndata: [DONE]\n\n"
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=body)))
    async with http:
        with pytest.raises(RuntimeError, match="malformed stream chunk"):
            await anext(OpenAICompatClient(router, http).stream("chat", []))


@pytest.mark.parametrize("cancel", [False, True], ids=["aclose", "cancel"])
async def test_stream_releases_response_when_interrupted(router: ModelRouter, cancel: bool) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "chat"))
    waiting = asyncio.Event()

    class PendingStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b': keepalive\n\ndata: {"choices":[]}\n\n'
            yield b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n'
            waiting.set()
            await asyncio.Event().wait()

        async def aclose(self) -> None:
            self.closed = True

    body = PendingStream()

    def respond(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, stream=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        stream = OpenAICompatClient(router, http).stream("chat", [])
        async with asyncio.timeout(2):
            assert await anext(stream) == "first"
            if cancel:
                pending = asyncio.create_task(anext(stream))
                await waiting.wait()
                pending.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await pending
            else:
                await stream.aclose()
        assert body.closed
        assert not http.is_closed


async def test_stream_surfaces_provider_errors(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig("chat", "openai", "https://model.test/v1", "cine"))
    error = 'data: {"error":{"message":"rate limit"}}\n\n'
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=error))
    async with httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(RuntimeError):
            await anext(OpenAICompatClient(router, http).stream("chat", []))


@pytest.fixture
def provider_api(tmp_path: Path):
    app = create_app(Settings(data_dir=tmp_path, api_token="config-token"))
    with TestClient(app) as http:
        http.headers["Authorization"] = "Bearer config-token"
        yield http


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_provider_endpoints_enforce_bearer_auth(provider_api: TestClient, method: str) -> None:
    body = {"slot": "chat", "provider": "openai", "api_key": "example-auth-key"}
    for authorization in ("", "Bearer wrong", "bearer config-token"):
        response = provider_api.request(
            method, "/api/v1/config/providers", json=body,
            headers={"Authorization": authorization},
        )
        assert response.status_code == 401
        assert "example-auth-key" not in response.text
    assert provider_api.get("/api/v1/config/providers").json() == {"slots": []}


def test_provider_api_accepts_single_and_batch_slots_and_redacts_keys(provider_api: TestClient) -> None:
    single = {
        "slot": "chat", "provider": "ollama", "base_url": "http://local/v1",
        "model": "cine", "api_key": "example-1234", "options": {"temperature": 0.4},
    }
    response = provider_api.put("/api/v1/config/providers", json=single)
    assert response.status_code == 200
    assert response.json()["slots"][0]["api_key_masked"] == "****1234"
    assert "example-1234" not in response.text
    batch = {"slots": [
        {"slot": "embedding", "provider": "ollama", "model": "encode", "api_key": ""},
        {"slot": "tmdb", "provider": "tmdb", "api_key": "short"},
    ]}
    response = provider_api.put("/api/v1/config/providers", json=batch)
    assert response.status_code == 200
    response = provider_api.get("/api/v1/config/providers")
    assert response.status_code == 200
    slots = {row["slot"]: row for row in response.json()["slots"]}
    assert set(slots) == {"chat", "embedding", "tmdb"}
    assert slots["chat"]["options"] == {"temperature": 0.4}
    assert slots["chat"]["has_api_key"] is True
    assert slots["embedding"]["has_api_key"] is False
    assert "example-1234" not in response.text
    assert all("api_key" not in slot and "api_key_ref" not in slot for slot in slots.values())


@pytest.mark.parametrize("key_update", [{}, {"api_key": None}])
def test_provider_partial_put_preserves_saved_key(provider_api: TestClient, key_update: dict) -> None:
    original = {
        "slot": "chat", "provider": "ollama", "base_url": "http://local/v1",
        "model": "before", "api_key": "example-4567", "options": {"temperature": 0.8},
    }
    assert provider_api.put("/api/v1/config/providers", json=original).status_code == 200
    update = {"slot": "chat", "model": "after", **key_update}
    response = provider_api.put("/api/v1/config/providers", json=update)
    assert response.status_code == 200
    saved = response.json()["slots"][0]
    assert saved["model"] == "after"
    assert saved["provider"] == "ollama"
    assert saved["base_url"] == "http://local/v1"
    assert saved["options"] == {"temperature": 0.8}
    assert saved["api_key_masked"] == "****4567"
    assert "example-4567" not in response.text
    assert provider_api.app.state.model_router.get_slot("chat").api_key == "example-4567"
    cleared = provider_api.put("/api/v1/config/providers", json={"slot": "chat", "api_key": ""})
    assert cleared.status_code == 200
    assert cleared.json()["slots"][0]["api_key_masked"] == ""
    assert cleared.json()["slots"][0]["has_api_key"] is False


def test_new_fallback_slot_does_not_copy_chat_credentials(provider_api: TestClient) -> None:
    response = provider_api.put("/api/v1/config/providers", json={
        "slot": "chat", "provider": "openai", "api_key": "chat-only-key",
    })
    assert response.status_code == 200
    response = provider_api.put("/api/v1/config/providers", json={
        "slot": "vision", "provider": "ollama", "model": "vision",
    })
    assert response.status_code == 200
    slots = {row["slot"]: row for row in response.json()["slots"]}
    assert slots["vision"]["has_api_key"] is False
    assert provider_api.app.state.model_router.get_slot("vision").api_key == ""


def test_provider_validation_is_redacted_and_does_not_partially_write(provider_api: TestClient) -> None:
    payloads = [
        {"slot": "chat", "api_key": "example-sensitive-key"},
        {"slot": "unsupported", "provider": "openai", "api_key": "example-sensitive-key"},
        {"slots": [
            {"slot": "chat", "provider": "openai", "api_key": "example-sensitive-key"},
            {"slot": "vision", "api_key": "example-sensitive-key"},
        ]},
        {"slot": "chat", "provider": "openai", "api_key": {"value": "example-sensitive-key"}},
    ]
    for payload in payloads:
        response = provider_api.put("/api/v1/config/providers", json=payload)
        assert response.status_code == 422
        assert "example-sensitive-key" not in response.text
        assert provider_api.get("/api/v1/config/providers").json() == {"slots": []}


PROVIDERS = "/api/v1/config/providers"
TARGET = {"provider": "openai", "base_url": "https://gateway.test/v1", "model": "custom-multi"}


def test_catalog_is_offline_exact_and_does_not_change_routes(provider_api: TestClient) -> None:
    catalog = provider_api.get(PROVIDERS + "?include_catalog=true").json()["capability_catalog"]
    assert {"chat", "tools", "thinking", "vision"} <= set(catalog["qwen3.5:4b"])
    assert "vision" in catalog["gpt-4o-mini"]
    assert "custom-multi" not in catalog
    assert provider_api.get(PROVIDERS).json() == {"slots": []}


@pytest.mark.parametrize("association", [
    {"slots": ["vision"]},
    {"slots": ["vision"], "vision_consent": {**TARGET, "base_url": "https://gateway.test/v2"}},
    {"slots": ["vision"], "vision_consent": {**TARGET, "model": "other"}},
    {"slots": ["vision"], "vision_consent": {**TARGET, "provider": "another"}},
    {"slots": [], "vision_consent": TARGET},
    {"slots": ["tools"]}, {"slots": ["tmdb"]}, {"slots": ["douban"]}, {"slots": ["chat"]},
])
def test_invalid_association_rejects_whole_batch(provider_api: TestClient, association) -> None:
    response = provider_api.put(PROVIDERS, json={"slots": [
        {"slot": "memory", "provider": "ollama"},
        {"slot": "chat", **TARGET, "api_key": "never-echo-this", "association": association},
    ]})
    assert response.status_code == 422 and "never-echo-this" not in response.text
    assert provider_api.get(PROVIDERS).json()["slots"] == []


@pytest.mark.parametrize("change", [
    {"base_url": "https://gateway.test/different/v1"}, {"model": "other"}, {"provider": "custom"},
])
def test_authorization_is_target_bound_even_for_partial_updates(provider_api: TestClient, change) -> None:
    router = provider_api.app.state.model_router
    association = {"slots": ["vision", "embedding"], "vision_consent": TARGET}
    original = {"slot": "chat", **TARGET, "base_url": "https://GATEWAY.test:443/v1/chat/completions/",
                "association": association, "options": {"temperature": 0.3}}
    response = provider_api.put(PROVIDERS, json=original)
    assert response.status_code == 200
    saved, = response.json()["slots"]
    assert saved["options"] == original["options"] and saved["association"] == association
    assert provider_api.get(PROVIDERS).json()["slots"] == [saved]
    assert router.is_configured("vision") and not router.is_configured("memory")
    assert provider_api.put(PROVIDERS, json={"slot": "chat", "options": {"temperature": 0.4}}).is_success
    assert router.is_configured("vision")
    assert provider_api.put(PROVIDERS, json={"slot": "chat", **change}).is_success
    assert not any(router.is_configured(slot) for slot in ("vision", "embedding", "memory"))
    assert provider_api.put(PROVIDERS, json={"slot": "chat", **TARGET}).is_success
    assert not router.is_configured("vision")
    assert provider_api.put(PROVIDERS, json={"slot": "chat", "association": {"slots": ["vision"]}}).status_code == 422


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://[::1]:8080", "http://localhost:8000"])
def test_local_vision_still_needs_opt_in_and_supports_revocation(provider_api: TestClient, url: str) -> None:
    router = provider_api.app.state.model_router
    chat = {"slot": "chat", "provider": "ollama", "base_url": url, "model": "qwen3.5:4b"}
    assert provider_api.put(PROVIDERS, json=chat).is_success
    assert not router.is_configured("vision")
    assert provider_api.put(PROVIDERS, json={**chat, "association": {"slots": ["vision"]}}).is_success
    assert router.get_slot("vision").model == chat["model"]
    assert provider_api.put(PROVIDERS, json={**chat, "association": {"slots": []}}).is_success
    assert not router.is_configured("vision")


def test_links_must_use_the_chat_contract(provider_api: TestClient) -> None:
    grant = {"slots": ["vision"], "vision_consent": TARGET}
    for fields in (
        {"slot": "chat", "options": {"_cine_association": grant}},
        {"slot": "vision", "association": grant},
        {"slot": "chat", "provider": "ollama", "association": {"slots": ["stt"]}},
    ):
        assert provider_api.put(PROVIDERS, json={**TARGET, **fields}).status_code == 422
    assert provider_api.get(PROVIDERS).json()["slots"] == []


async def test_associated_requests_use_one_key_and_no_routing_metadata(provider_api: TestClient) -> None:
    from app.voice.providers import VoiceService
    from app.watch.vision import read_frame

    calls = []

    def respond(request: httpx.Request):
        calls.append(request.url.path)
        assert request.headers["authorization"] == "Bearer test-key-not-returned"
        assert b"association" not in request.content and b"vision_consent" not in request.content
        if request.url.path.endswith("/transcriptions"):
            assert b"custom-multi" in request.content
            return httpx.Response(200, json={"text": "speech"})
        body = json.loads(request.content)
        assert body["model"] == TARGET["model"]
        if request.url.path.endswith("/speech"):
            return httpx.Response(200, content=b"audio")
        if request.url.path.endswith("/embeddings"):
            assert set(body) == {"model", "input"}
            return httpx.Response(200, json={"data": [{"embedding": [0.5]}]})
        is_vision = len(calls) == 1
        assert (b"image_url" in request.content) == is_vision
        text = json.dumps({"visual_description": "蓝色小船"}) if is_vision else "text"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    router = provider_api.app.state.model_router
    chat = {"slot": "chat", **TARGET, "api_key": "test-key-not-returned", "options": {"temperature": 0.5}}
    assert provider_api.put(PROVIDERS, json=chat).is_success
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        llm = OpenAICompatClient(router, http_client=client)
        voice = VoiceService(router, http_client=client)
        assert (await read_frame(llm, "ZmFrZQ==", read_subtitle=False)).status == "unavailable"
        slots = ["vision", "memory", "embedding", "tts", "stt"]
        response = provider_api.put(PROVIDERS, json={"slot": "chat", "association": {
            "slots": slots, "vision_consent": TARGET,
        }})
        assert response.is_success and chat["api_key"] not in response.text
        assert [cfg["slot"] for cfg in response.json()["slots"]] == ["chat"]
        assert all(router.get_configured_slot(slot) is None for slot in slots)
        assert all(router.get_slot(slot).slot == slot for slot in slots)
        assert provider_api.get("/api/v1/health").json()["capabilities"]["vision_configured"]
        assert not calls
        assert (await read_frame(llm, "ZmFrZQ==", read_subtitle=False)).description == "蓝色小船"
        assert await llm.complete("chat", [{"role": "user", "content": "hello"}]) == "text"
        assert await llm.embed("query") == [0.5]
        assert (await voice.synthesize("hello", "alloy"))[0] == b"audio"
        assert await voice.transcribe(b"audio") == "speech"
        assert provider_api.put(PROVIDERS, json={"slot": "chat", "association": {"slots": []}}).is_success
        assert (await read_frame(llm, "ZmFrZQ==", read_subtitle=False)).status == "unavailable"
        assert not any(router.is_configured(slot) for slot in slots)
        assert calls == ["/v1/chat/completions", "/v1/chat/completions", "/v1/embeddings",
                         "/v1/audio/speech", "/v1/audio/transcriptions"]


def test_health_capabilities_track_saved_and_fallback_slots(provider_api: TestClient) -> None:
    app = provider_api.app
    assert isinstance(app.state.model_router, ModelRouter)
    assert isinstance(app.state.llm_client, OpenAICompatClient)
    caps = provider_api.get("/api/v1/health").json()["capabilities"]
    assert caps["chat_configured"] is False
    assert caps["vision_configured"] is False
    assert caps["embedding_configured"] is False
    response = provider_api.put("/api/v1/config/providers", json={
        "slot": "chat", "provider": "openai", "api_key": "example-capability-key",
    })
    assert response.status_code == 200
    health = provider_api.get("/api/v1/health")
    assert "example-capability-key" not in health.text
    caps = health.json()["capabilities"]
    assert caps["chat_configured"] is True
    assert caps["memory_configured"] is True
    assert caps["vision_configured"] is False
    assert caps["embedding_configured"] is False


@pytest.mark.parametrize("bad_content", [None, {"unexpected": "value"}])
async def test_complete_rejects_non_text_provider_content(router: ModelRouter, bad_content) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "cine"))
    transport = httpx.MockTransport(lambda req: httpx.Response(
        200, json={"choices": [{"message": {"content": bad_content}}]},
    ))
    async with httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(RuntimeError, match="malformed completion payload"):
            await OpenAICompatClient(router, http).complete("chat", [])


@pytest.mark.parametrize("body", [b"not-json", b"{bad"])
async def test_complete_rejects_invalid_or_non_object_json(router: ModelRouter, body: bytes) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "cine"))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=body))
    async with httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(RuntimeError, match="malformed JSON payload"):
            await OpenAICompatClient(router, http).complete("chat", [])


async def test_stream_rejects_invalid_json_event(router: ModelRouter) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "cine"))
    transport = httpx.MockTransport(lambda req: httpx.Response(
        200, content=b"data: not-json\n\ndata: [DONE]\n\n",
        headers={"content-type": "text/event-stream"},
    ))
    async with httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(RuntimeError, match="malformed stream chunk"):
            await anext(OpenAICompatClient(router, http).stream("chat", []))


async def test_plain_complete_owns_default_http_client(
    router: ModelRouter, monkeypatch: pytest.MonkeyPatch,
) -> None:
    router.upsert_slot(SlotConfig("chat", "ollama", "http://local/v1", "cine"))

    def respond(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"model": "cine", "messages": [], "stream": False}
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: http)
    assert await OpenAICompatClient(router).complete("chat", []) == "hello"
    assert http.is_closed


@pytest.mark.parametrize("operation", ["complete", "embed", "stream"])
async def test_provider_http_errors_remain_visible(router: ModelRouter, operation: str) -> None:
    for slot in ("chat", "embedding"):
        router.upsert_slot(SlotConfig(slot, "openai", "https://provider.test/v1", "cine"))
    transport = httpx.MockTransport(lambda req: httpx.Response(429, json={"error": "rate limit"}))
    async with httpx.AsyncClient(transport=transport) as http:
        client = OpenAICompatClient(router, http)
        with pytest.raises(httpx.HTTPStatusError) as failure:
            if operation == "stream":
                await anext(client.stream("chat", []))
            elif operation == "embed":
                await client.embed("hello")
            else:
                await client.complete("chat", [])
        assert failure.value.response.status_code == 429
        assert not http.is_closed


def test_duplicate_batch_slots_are_rejected_without_losing_credentials(provider_api: TestClient) -> None:
    assert provider_api.put("/api/v1/config/providers", json={
        "slot": "chat", "provider": "ollama", "api_key": "before-key",
    }).status_code == 200
    response = provider_api.put("/api/v1/config/providers", json={"slots": [
        {"slot": "chat", "api_key": "after-key"},
        {"slot": "chat", "model": "updated"},
    ]})
    assert response.status_code == 422
    assert provider_api.app.state.model_router.get_slot("chat").api_key == "before-key"


@pytest.mark.parametrize(("raw_url", "expected_endpoint"), [
    ("http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/chat/completions"),
    ("https://gateway.test/v1/chat/completions/", "https://gateway.test/v1/chat/completions"),
    ("https://gateway.test/custom/prefix/", "https://gateway.test/custom/prefix/chat/completions"),
])
async def test_openai_client_normalizes_chat_endpoints_for_complete_and_stream(
    router: ModelRouter, raw_url: str, expected_endpoint: str,
) -> None:
    router.upsert_slot(SlotConfig("chat", "openai", raw_url, "cine"))
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        payload = json.loads(request.content)
        if payload.get("stream"):
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = OpenAICompatClient(router, http)
        assert await client.complete("chat", [{"role": "user", "content": "hi"}]) == "ok"
        assert "".join([c async for c in client.stream("chat", [{"role": "user", "content": "hi"}])]) == "ok"
    assert seen == [expected_endpoint, expected_endpoint]
