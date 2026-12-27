"""Synthetic Ollama protocol checks: no service, database, or configured LLM slot."""

import asyncio
import json

import httpx
import pytest

from app.cine.film_types import Extract
from app.local_ai.film import FilmLocal

TAG = "qwen3.5:4b"
QUESTION = "What does Tess keep?"
EVIDENCE = "Tess keeps the brass key in the greenhouse."
ANSWER = {"supported": True, "answer": "Tess keeps the brass key.", "quote": "brass key"}


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    async def deny(*args, **kwargs):
        pytest.fail("Unexpected real HTTP transport")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)


async def test_available_lists_only_installed_local_catalog_llms_in_catalog_order():
    def inventory(request):
        assert (request.url.scheme, request.url.host, request.url.port) == ("http", "127.0.0.1", 11434)
        assert (request.method, request.url.path) == ("GET", "/api/tags")
        assert not request.url.query and not request.content
        assert 0 < request.extensions["timeout"]["read"] <= 2
        return httpx.Response(200, json={"models": [
            {"name": TAG, "model": TAG}, {"name": TAG}, {"name": "qwen3.5:2b"},
            {"name": "vits-melo-tts-zh_en"}, {"name": "qwen3.5-4b"}, {"name": TAG + "-cloud"},
            {"name": "qwen3.5:9b", "remote_host": "external"},
            {"name": "qwen4:35b-a3b", "model": "other:cloud"},
            {"name": []}, {"model": "qwen3.5:9b"}, None,
        ]})

    local = FilmLocal(transport=httpx.MockTransport(inventory))
    assert await local.available() == ["qwen3.5:2b", TAG]


def chat_result(content, **overrides):
    message = {"role": "assistant", "content": content if isinstance(content, str) else json.dumps(content)}
    return httpx.Response(200, json={
        "model": TAG, "done": True, "done_reason": "stop", "message": message, **overrides,
    })


def mock_daemon(on_chat):
    def handle(request):
        assert (request.url.scheme, request.url.host, request.url.port) == ("http", "127.0.0.1", 11434)
        assert not request.url.query and "authorization" not in request.headers
        if request.url.path == "/api/tags":
            assert request.method == "GET" and not request.content
            return httpx.Response(200, json={"models": [{"name": TAG}]})
        assert (request.method, request.url.path) == ("POST", "/api/chat")
        return on_chat(request)

    return FilmLocal(transport=httpx.MockTransport(handle))


async def test_answer_returns_only_a_brief_grounded_claim(caplog):
    caplog.set_level("DEBUG")

    def chat(request):
        assert 0 < request.extensions["timeout"]["read"] <= 60
        body = json.loads(request.content)
        assert body["model"] == TAG and body["stream"] is False and body["think"] is False
        assert body["options"]["temperature"] == 0 and 0 < body["options"]["num_predict"] <= 128
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        assert json.loads(body["messages"][1]["content"]) == {"question": QUESTION, "evidence": EVIDENCE}
        assert "tools" not in body
        return chat_result(ANSWER)

    local = mock_daemon(chat)
    assert await local.answer(TAG, QUESTION, EVIDENCE) == "Tess keeps the brass key."
    assert QUESTION not in caplog.text and "Tess" not in caplog.text


@pytest.mark.parametrize("bad", [
    {"supported": False}, {"supported": 1}, {"uncertain": True}, {"quote": "green house"},
    {"quote": " "}, {"answer": "Tess keeps the silver key."}, {"answer": "Maybe."},
    {"answer": []}, {"answer": "k" * 161}, {"answer": "brass\nkey"},
    {"answer": "greenhouse"}, {"answer": "<think>brass</think>key"},
])
async def test_answer_abstains_on_uncertain_unsupported_or_malformed_claim(bad):
    local = mock_daemon(lambda _: chat_result({**ANSWER, **bad}))
    assert await local.answer(TAG, QUESTION, EVIDENCE) == ""


LINES = ["靠窗放着铜", "钥匙在蓝色的盒子里，盒子是小林送的。"]
NOTE = {"supported": True, "topic": "钥匙", "text": "钥匙在蓝色盒子里。", "quote": "钥匙在蓝色的盒子里"}


async def test_digest_requires_an_exact_contiguous_quote_in_one_line():
    def chat(request):
        body = json.loads(request.content)
        assert json.loads(body["messages"][1]["content"]) == {"lines": LINES}
        assert body["think"] is False and body["stream"] is False
        return chat_result(NOTE)

    result = await mock_daemon(chat).digest(TAG, LINES)
    assert result == Extract(topic="钥匙", text="钥匙在蓝色盒子里。", quote="钥匙在蓝色的盒子里")


@pytest.mark.parametrize("bad", [
    {"quote": "钥匙在蓝色盒子里"}, {"quote": "铜钥匙"}, {"quote": "铜 钥匙"},
    {"quote": "铜\n钥匙"}, {"quote": " 钥匙"}, {"quote": ""}, {"quote": 1},
    {"text": "钥匙在红色的盒子里"}, {"text": ""}, {"text": "钥匙\n"},
    {"topic": " "}, {"topic": "未知人名"}, {"supported": False}, {"lines": LINES},
])
async def test_digest_does_not_repair_fabricated_or_cross_line_evidence(bad):
    assert await mock_daemon(lambda _: chat_result({**NOTE, **bad})).digest(TAG, LINES) is None


@pytest.mark.parametrize("field,limit", [("topic", 64), ("text", 140), ("quote", 32)])
async def test_digest_exact_limits_reject_instead_of_truncating(field, limit):
    lines = ["甲" * 150, "乙"]
    note = {"supported": True, "topic": "甲", "text": "甲甲", "quote": "甲", field: "甲" * limit}
    local = mock_daemon(lambda _: chat_result(note))
    assert getattr(await local.digest(TAG, lines), field) == "甲" * limit
    note[field] += "甲"
    assert await local.digest(TAG, lines) is None


async def test_digest_never_echoes_the_full_batch():
    local = mock_daemon(lambda _: chat_result({**NOTE, "text": "钥匙在蓝色的盒子里。"}))
    assert await local.digest(TAG, ["钥匙在蓝色的盒子里"]) is None
    assert await local.digest(TAG, ["钥匙在蓝色的盒子里", "。"]) is None


async def test_invalid_inputs_and_off_model_never_contact_daemon():
    local = FilmLocal(transport=httpx.MockTransport(lambda _: pytest.fail("Unexpected request")))
    for tag in ("", "off", TAG + "-cloud", "qwen3.5-4b", "unlisted", "vits-melo-tts-zh_en"):
        assert await local.answer(tag, QUESTION, EVIDENCE) == ""
        assert await local.digest(tag, LINES) is None
    for question, evidence in ((" ", EVIDENCE), (QUESTION, " "), (QUESTION, "x" * 4097), ("x" * 513, EVIDENCE)):
        assert await local.answer(TAG, question, evidence) == ""
    for lines in ([], [""], ["a\nb"], ["x"] * 33, ["x" * 500] * 9, [None], ["\ud800"]):
        assert await local.digest(TAG, lines) is None


async def test_fresh_inventory_prevents_sending_to_uninstalled_or_remote_alias():
    inventory = iter([[{"name": TAG}], [], [{"name": TAG}, {"name": TAG, "remote_model": "remote"}]])

    def handle(request):
        assert (request.method, request.url.path) == ("GET", "/api/tags")
        assert not request.content
        return httpx.Response(200, json={"models": next(inventory)})

    local = FilmLocal(transport=httpx.MockTransport(handle))
    assert await local.available() == [TAG]
    assert await local.answer(TAG, QUESTION, EVIDENCE) == ""
    assert await local.digest(TAG, LINES) is None


async def test_ignores_proxies_and_never_follows_content_redirects(monkeypatch):
    client = httpx.AsyncClient

    def isolated(**kwargs):
        assert kwargs["trust_env"] is False
        return client(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", isolated)
    calls = []

    def redirect(request):
        calls.append(request.url.path)
        return httpx.Response(307, headers={"Location": "//external.invalid/collect"})

    local = mock_daemon(redirect)
    assert await local.answer(TAG, QUESTION, EVIDENCE) == ""
    assert await local.digest(TAG, LINES) is None
    assert calls == ["/api/chat", "/api/chat"]


@pytest.mark.parametrize("reason", [httpx.ReadTimeout, httpx.ConnectError, TimeoutError])
async def test_offline_at_either_request_never_falls_back(reason, caplog):
    def offline(_):
        raise reason(EVIDENCE)

    assert await FilmLocal(transport=httpx.MockTransport(offline)).available() == []
    local = mock_daemon(offline)
    assert await local.answer(TAG, QUESTION, EVIDENCE) == ""
    assert await local.digest(TAG, LINES) is None
    assert EVIDENCE not in caplog.text


@pytest.mark.parametrize("response", [
    lambda: httpx.Response(503), lambda: httpx.Response(200, content=b"\xff"),
    lambda: httpx.Response(200, json=[]), lambda: httpx.Response(200, content=b"[" * 5000),
    lambda: chat_result(ANSWER, model="other"), lambda: chat_result(ANSWER, done=False),
    lambda: chat_result(ANSWER, done_reason="length"), lambda: chat_result(ANSWER, error="offline"),
    lambda: chat_result(ANSWER, padding=" " * (32 * 1024)), lambda: chat_result("not JSON"),
    lambda: chat_result(" " * 2048 + json.dumps(ANSWER)),
    lambda: chat_result('{"supported":false,' + json.dumps(ANSWER)[1:]),
])
async def test_never_accepts_malformed_or_partial_ollama_responses(response):
    assert await mock_daemon(lambda _: response()).answer(TAG, QUESTION, EVIDENCE) == ""


@pytest.mark.parametrize("operation", ["available", "answer", "digest"])
async def test_cancelling_inflight_request_propagates_to_caller(operation):
    entered = asyncio.Event()

    async def block(request):
        if operation != "available" and request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": TAG}]})
        entered.set()
        await asyncio.Event().wait()

    local = FilmLocal(transport=httpx.MockTransport(block))
    args = {"available": (), "answer": (TAG, QUESTION, EVIDENCE), "digest": (TAG, LINES)}
    task = asyncio.create_task(getattr(local, operation)(*args[operation]))
    await asyncio.wait_for(entered.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("evidence", [
    "Tess never keeps the brass key.", "Tess probably keeps the brass key.",
    "Tess keeps the list. Kim keeps the brass key.",
])
async def test_answer_cannot_discard_negation_uncertainty_or_cross_sentences(evidence):
    local = mock_daemon(lambda _: chat_result(ANSWER))
    assert await local.answer(TAG, QUESTION, evidence) == ""


async def test_digest_repeated_quote_cannot_join_two_different_facts():
    reply = {"supported": True, "topic": "green key", "text": "key opens the vault", "quote": "key"}
    local = mock_daemon(lambda _: chat_result(reply))
    assert await local.digest(TAG, ["The green key fell.", "The gold key opens the vault."]) is None


@pytest.mark.parametrize("line,quote,answer,expected", [
    ("开船的人不是船长", "不是船长", "船长", ""),
    ("开船的人不是船长", "船长", "是船长", ""),
    ("开船的人不是船长", "不是船长", "不是船长", "不是船长"),
    ("开船的人是船长", "船长", "船长", "船长"),
    ("开船的人可能是船长", "船长", "船长", ""),
    ("开船的人是船长，但尚未证实", "船长", "船长", ""),
    ("开船的人大概是船长", "船长", "船长", ""),
    ("开船的人没有见到船长", "见到船长", "见到船长", ""),
    ("开船的人并非不是船长", "不是船长", "不是船长", ""),
])
async def test_short_answer_preserves_source_polarity(line, quote, answer, expected):
    local = mock_daemon(lambda _: chat_result({"supported": True, "answer": answer, "quote": quote}))
    assert await local.answer(TAG, "开船的人是船长吗？", "天气晴朗。\n" + line) == expected


async def test_digest_checks_negation_on_fact_but_allows_entity_topic():
    lines = ["开船的人不是船长"]
    note = {"supported": True, "topic": "船长", "text": "不是船长", "quote": "不是船长"}
    local = mock_daemon(lambda _: chat_result(note))
    assert await local.digest(TAG, lines) == Extract(topic="船长", text="不是船长", quote="不是船长")
    note["text"] = "是船长"
    assert await local.digest(TAG, lines) is None
