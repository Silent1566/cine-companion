import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.llm.router import SlotConfig
from app.main import create_app

PROVIDERS = "/api/v1/config/providers"
PROBE = PROVIDERS + "/chat/test"
CHAT = {"slot": "chat", "provider": "openai", "base_url": "https://gateway.test", "model": "cine"}


@pytest.fixture
def gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for prefix in ("OPENAI", "CINE_CHAT"):
        for field in ("BASE_URL", "MODEL", "API_KEY"):
            monkeypatch.delenv(f"{prefix}_{field}", raising=False)
    app = create_app(Settings(data_dir=tmp_path, static_dir=tmp_path, api_token="service-only"))
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "private reply"}}]})

    upstream = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    app.state.llm_client.http_client = upstream
    with TestClient(app, headers={"Authorization": "Bearer service-only"}) as api:
        yield api, requests, app.state.model_router
    asyncio.run(upstream.aclose())


@pytest.mark.parametrize(("url", "base"), [
    (" http://127.0.0.1:8080 ", "http://127.0.0.1:8080/v1"),
    ("https://GATEWAY.test:443///", "https://gateway.test/v1"),
    ("http://[::1]:9000/v1/", "http://[::1]:9000/v1"),
    ("https://gateway.test/v1/chat/completions/", "https://gateway.test/v1"),
    ("https://gateway.test/chat/completions", "https://gateway.test/v1"),
    ("https://gateway.test/api/Case/", "https://gateway.test/api/Case"),
    ("https://gateway.test/proxy/v2/chat/completions", "https://gateway.test/proxy/v2"),
])
def test_save_and_probe_use_the_same_destination(gateway, url, base):
    api, requests, router = gateway
    candidate = {**CHAT, "base_url": url, "model": " cine "}
    saved = api.put(PROVIDERS, json=candidate)
    assert saved.status_code == 200
    assert saved.json()["slots"][0]["base_url"] == base
    assert router.get_slot("chat").model == "cine"
    assert not requests
    response = api.post(PROBE, json=candidate)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "model": "cine"}
    assert len(requests) == 1
    assert requests[0].url == base + "/chat/completions"
    assert "authorization" not in requests[0].headers


def test_probe_is_authenticated_one_private_free_turn_and_does_not_save(gateway):
    api, requests, router = gateway
    original = router.upsert_slot(SlotConfig(
        "chat", "openai", "https://gateway.test/v1/", "old", "saved-only", {"user": "private"},
    ))
    candidate = {**CHAT, "options": {"messages": ["private"], "user": "private"}}
    for header in ("", "Bearer wrong"):
        assert api.post(PROBE, json=candidate, headers={"Authorization": header}).status_code == 401
    assert not requests
    response = api.post(PROBE, json=candidate)
    assert response.json() == {"ok": True, "model": "cine"}
    assert router.get_slot("chat") == original
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST" and request.headers["authorization"] == "Bearer saved-only"
    body = json.loads(request.content)
    assert body["model"] == "cine" and body["stream"] is False
    assert 0 < body["max_tokens"] <= 16
    assert len(body["messages"]) == 1 and body["messages"][0]["role"] == "user"
    assert len(body["messages"][0]["content"]) < 32
    assert b"private" not in request.content and b"service-only" not in request.content
    assert api.put(PROVIDERS, json=CHAT).status_code == 200
    assert router.get_slot("chat").api_key == original.api_key
    assert router.get_slot("chat").options == original.options


def test_key_is_bound_to_old_destination_even_in_batch(gateway):
    api, requests, router = gateway
    original = router.upsert_slot(SlotConfig("chat", "openai", CHAT["base_url"], "old", "saved-only"))
    other = router.upsert_slot(SlotConfig("tts", "custom_http", "https://voice.test/", api_key="audio-only"))
    for target in ("http://gateway.test", "https://elsewhere.test", "https://gateway.test:8081",
                   "https://gateway.test/custom"):
        for key in ({}, {"api_key": None}):
            candidate = {**CHAT, "base_url": target, **key}
            batch = {"slots": [{"slot": "tts", "model": "changed"}, candidate]}
            for response in (api.post(PROBE, json=candidate), api.put(PROVIDERS, json=batch)):
                assert response.status_code == 422
                assert "密钥" in response.json()["detail"] and "saved-only" not in response.text
            assert router.get_slot("chat") == original and router.get_slot("tts") == other
    assert not requests


@pytest.mark.parametrize("key", ["", "replacement"])
def test_changed_destination_accepts_explicit_key_choice_without_mutating_on_test(gateway, key):
    api, requests, router = gateway
    former = router.upsert_slot(SlotConfig("chat", "openai", "https://old.test/v1", "old", "saved-only"))
    candidate = {**CHAT, "api_key": key}
    assert api.post(PROBE, json=candidate).status_code == 200
    assert requests[0].headers.get("authorization") == (f"Bearer {key}" if key else None)
    assert router.get_slot("chat") == former
    saved = api.put(PROVIDERS, json=candidate)
    assert saved.status_code == 200 and "replacement" not in saved.text
    assert router.get_slot("chat").api_key == key
    assert len(requests) == 1


def test_invalid_chat_inputs_never_reach_gateway_or_echo_secrets(gateway):
    api, requests, router = gateway
    for url in ("", "ftp://gateway.test", "http://", "http://gateway.test:70000", "http://bad host",
                "https://user:private@gateway.test", "https://@gateway.test", "https://gateway.test?",
                "https://gateway.test#", "https://gateway.test?key=private", "https://gateway.test/#private"):
        candidate = {**CHAT, "base_url": url, "api_key": "private"}
        for response in (api.post(PROBE, json=candidate), api.put(PROVIDERS, json=candidate)):
            assert response.status_code == 422 and "地址" in response.json()["detail"]
            assert "private" not in response.text
    for update in ({"slot": "tts"}, {"provider": ""}, {"model": " "}, {"model": None},
                   {"base_url": None}, {"api_key": {"value": "private"}}, {"unknown": "private"}):
        response = api.post(PROBE, json={**CHAT, **update})
        assert response.status_code == 422 and "private" not in response.text
    assert api.post(PROBE, json={"slots": [CHAT]}).status_code == 422
    assert api.post(PROBE, content=b"{private").status_code == 422
    assert not requests and router.list_redacted() == []


async def test_probe_errors_are_actionable_and_never_echo_the_upstream(gateway):
    api, _, router = gateway
    outcomes = [
        (httpx.ConnectError("private"), "连接"), (httpx.ReadTimeout("private"), "超时"),
        (TimeoutError("private"), "超时"), (401, "密钥"), (403, "密钥"), (400, "模型"),
        (404, "路径"), (429, "限流"), (503, "网关"), ("<html>private</html>", "JSON"),
        ({"error": "private"}, "对话"), ({"choices": [{"message": {"content": " "}}]}, "对话"),
        (307, "地址"),
    ]
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, int):
            return httpx.Response(outcome, text="private", headers={"Location": "https://elsewhere.test"})
        if isinstance(outcome, str):
            return httpx.Response(200, text=outcome)
        return httpx.Response(200, json=outcome)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as upstream:
        api.app.state.llm_client.http_client = upstream
        for outcome, hint in outcomes:
            response = api.post(PROBE, json={**CHAT, "api_key": "model-only"})
            assert response.status_code >= 400 and hint in response.json()["detail"]
            assert "model-only" not in response.text and "private" not in response.text
    assert len(requests) == len(outcomes) and router.list_redacted() == []


def test_probe_does_not_leak_env_key_and_rejects_bad_key_chars(gateway, monkeypatch: pytest.MonkeyPatch):
    api, requests, router = gateway
    monkeypatch.setenv("OPENAI_BASE_URL", "https://env.test/v1")
    monkeypatch.setenv("OPENAI_MODEL", "env-model")
    monkeypatch.setenv("OPENAI_API_KEY", "env-secret-only")
    response = api.post(PROBE, json=CHAT)
    assert response.status_code == 200
    assert len(requests) == 1 and "authorization" not in requests[0].headers
    assert router.list_redacted() == []
    bad_provider = api.post(PROBE, json={"slot": "chat", "base_url": CHAT["base_url"], "model": "cine", "api_key": "private"})
    assert bad_provider.status_code == 422 and "服务商" in bad_provider.json()["detail"]
    assert "private" not in bad_provider.text
    for bad_key in ("bad\nkey", "中文密钥"):
        bad_resp = api.post(PROBE, json={**CHAT, "api_key": bad_key})
        assert bad_resp.status_code == 422 and "密钥" in bad_resp.json()["detail"]
        assert bad_key not in bad_resp.text
    assert len(requests) == 1


def test_probe_closes_default_http_client_and_disables_redirects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app = create_app(Settings(data_dir=tmp_path, static_dir=tmp_path, api_token="service-only"))
    created: list[tuple[dict, httpx.AsyncClient]] = []
    real_async_client = httpx.AsyncClient

    def fake_async_client(**kwargs):
        client = real_async_client(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
        ))
        created.append((kwargs, client))
        return client

    monkeypatch.setattr(httpx, "AsyncClient", fake_async_client)
    with TestClient(app, headers={"Authorization": "Bearer service-only"}) as api:
        response = api.post(PROBE, json=CHAT)
    assert response.status_code == 200 and response.json() == {"ok": True, "model": "cine"}
    assert len(created) == 1
    kwargs, client = created[0]
    assert kwargs["follow_redirects"] is False
    assert 0 < kwargs["timeout"] <= 30
    assert client.is_closed
