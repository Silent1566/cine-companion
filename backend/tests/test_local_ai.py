"""End-to-end Local AI Hub tests; all runtime and network boundaries are offline."""

import asyncio
import io
import json
import struct
import sys
import tarfile
import wave
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.api.rest_local_ai import router
from app.config import Settings
from app.db.database import Database
from app.llm.router import ModelRouter, SlotConfig
from app.local_ai import hardware
from app.local_ai.catalog import CATALOG_BY_ID
from app.local_ai.manager import LocalModelManager
from app.local_ai.voice_runtime import LocalSherpaSTTProvider, LocalSherpaTTSProvider

LLM = "qwen3.5-4b"
TTS = "tts-kokoro-v1.1"
STT = "stt-sensevoice-int8"


def archive(model_id, unsafe=None):
    root = CATALOG_BY_ID[model_id].archive_root
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:bz2") as tar:
        for name in ("model.onnx", "tokens.txt", "voices.bin"):
            member = tarfile.TarInfo(f"{root}/{name}")
            member.size = 4
            tar.addfile(member, io.BytesIO(b"test"))
        if unsafe:
            member = tarfile.TarInfo(unsafe)
            if unsafe == "link":
                member.type = tarfile.SYMTYPE
                member.linkname = "../evil"
            tar.addfile(member)
    return data.getvalue()


@pytest.fixture
async def hub(tmp_path, monkeypatch):
    db = Database(tmp_path / "test.db")
    db.initialize()
    routes = ModelRouter(db, Settings(data_dir=tmp_path))
    monkeypatch.setattr(hardware, "_cpu_name", lambda: "CPU")
    monkeypatch.setattr(hardware, "_ram_gb", lambda: 16.0)
    monkeypatch.setattr(hardware, "_gpu", lambda: ("GPU", 8.0))
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "ollama.exe")
    state = SimpleNamespace(db=db, routes=routes, tags=["qwen3.5:2b"], offline=False,
                            pull=None, unsafe=None, requests=[], probe_content="PRIVATE_PROBE_REPLY",
                            probe_error=False, probe_requests=[], digest="synthetic-id", probe_model="qwen3.5:4b",
                            wait_probe=None, probe_started=asyncio.Event())

    async def handle(request):
        state.requests.append(request)
        url = str(request.url)
        if url == "http://127.0.0.1:1234/v1/models":
            return httpx.Response(200, json={"data": [{"id": "studio"}]})
        if request.url.host == "127.0.0.1" and state.offline:
            raise httpx.ConnectError("not listening", request=request)
        if url == "http://127.0.0.1:11434/api/tags":
            return httpx.Response(200, json={"models": [{"name": tag, "digest": state.digest} for tag in state.tags]})
        if request.method == "POST" and url == "http://127.0.0.1:11434/v1/chat/completions":
            state.probe_requests.append(request)
            state.probe_started.set()
            if state.wait_probe:
                await state.wait_probe.wait()
            if state.probe_error:
                raise httpx.ConnectError("PRIVATE_PROVIDER_EXCEPTION", request=request)
            return httpx.Response(200, json={"model": state.probe_model,
                                             "choices": [{"message": {"content": state.probe_content}}]})
        if request.method == "POST" and url == "http://127.0.0.1:11434/api/pull":
            return httpx.Response(200, stream=state.pull)
        if request.method == "DELETE" and url == "http://127.0.0.1:11434/api/delete":
            state.tags.remove(json.loads(request.content)["name"])
            return httpx.Response(200)
        for model_id in (TTS, STT):
            if url == CATALOG_BY_ID[model_id].download_url:
                return httpx.Response(200, content=archive(model_id, state.unsafe))
        raise AssertionError(f"unexpected request: {request}")

    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        manager = LocalModelManager(db, routes, tmp_path, http_client=client)
        app.state.local_ai_manager = manager
        state.manager = manager
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test/api/v1/local-ai/") as api:
            state.api = api
            try:
                yield state
            finally:
                await manager.aclose()


def model(status, model_id):
    return next(m for m in status["models"] if m["id"] == model_id)


async def wait_for_job(api, job_id):
    async with asyncio.timeout(5):
        while True:
            job = (await api.get(f"jobs/{job_id}")).json()
            if job["status"] in {"ready", "failed"}:
                return job
            await asyncio.sleep(0.01)


async def install(api, model_id):
    job = (await api.post("install", json={"model_id": model_id})).json()
    assert job["model_id"] == model_id and job["status"] == "queued"
    return await wait_for_job(api, job["job_id"])


async def test_status_detects_tags_and_recommends_tier_until_refresh(hub, monkeypatch):
    status = (await hub.api.get("status")).json()
    profile = status["hardware"]
    assert (profile["cpu"], profile["ram_gb"], profile["gpu_name"], profile["vram_gb"]) == ("CPU", 16, "GPU", 8)
    assert profile["ollama_installed"] and profile["ollama_running"]
    assert profile["ollama_models"] == ["qwen3.5:2b"]
    assert profile["lmstudio_running"] and profile["lmstudio_models"] == ["studio"]
    assert isinstance(profile["sherpa_onnx_available"], bool)
    assert profile["recommended_llm_id"] == "qwen3.5-9b"
    assert model(status, "qwen3.5-9b")["recommended_for_device"]
    assert model(status, "qwen3.5-2b")["installed"] and not model(status, LLM)["installed"]
    assert all(max(r.extensions["timeout"].values()) <= 1.5 for r in hub.requests)
    hub.offline = True
    monkeypatch.setattr(hardware, "_gpu", lambda: ("", 0))
    assert (await hub.api.get("status")).json()["hardware"] == profile
    fresh = (await hub.api.post("detect")).json()
    assert not fresh["hardware"]["ollama_running"]
    assert model(fresh, LLM)["recommended_for_device"]


async def test_hybrid_activation_updates_only_requested_slots(hub):
    cloud = SlotConfig("chat", "openai", model="cloud", api_key="private")
    hub.routes.upsert_slot(cloud)
    body = {"model_id": LLM, "slots": ["memory", "vision"], "ollama_base_url": "http://localhost:11434/"}
    response = await hub.api.post("activate", json=body)
    assert response.json() == {"activated": True, "model_id": LLM, "slots": ["memory", "vision"]}
    assert hub.routes.get_slot("chat") == cloud
    for slot in ("memory", "vision"):
        assert hub.routes.get_slot(slot) == SlotConfig(
            slot, "ollama", "http://localhost:11434/v1", "qwen3.5:4b", options={"local_model_id": LLM}
        )
    status = (await hub.api.get("status")).json()
    assert "private" not in str(status)
    assert set(model(status, LLM)["active_slots"]) == {"memory", "vision"}
    assert status["active_routing"]["memory_model"] == "qwen3.5:4b"
    assert status["active_routing"]["chat_model"] == "cloud"
    bad = await hub.api.post("activate", json={"model_id": LLM, "slots": ["chat", "tts"]})
    assert bad.status_code == 422 and hub.routes.get_slot("chat") == cloud
    assert (await hub.api.post("activate", json={"model_id": LLM})).json()["slots"] == ["chat"]
    assert hub.routes.get_slot("chat").base_url == "http://127.0.0.1:11434/v1"


@pytest.mark.parametrize("failure", ["offline", "missing_tag", "provider_error", "empty_reply", "wrong_reply_tag"])
async def test_local_model_trial_failures_never_change_a_configured_slot(hub, failure):
    previous = SlotConfig("chat", "openai", "https://provider.invalid/v1", "private-model", "PRIVATE_API_KEY", {"keep": True})
    hub.routes.upsert_slot(previous)
    hub.tags.append("qwen3.5:4b")
    if failure == "offline":
        hub.offline = True
    elif failure == "missing_tag":
        hub.tags.remove("qwen3.5:4b")
    elif failure == "provider_error":
        hub.probe_error = True
    elif failure == "wrong_reply_tag":
        hub.probe_model = "qwen3.5:2b"
    else:
        hub.probe_content = "  "

    response = await hub.api.post("trial", json={"model_id": LLM, "slot": "chat"})

    assert response.status_code == 200
    result = response.json()
    assert result["ok"] is False and "trial_id" not in result
    assert 0 <= result["duration_ms"] <= 15000
    assert result["reason"] == {
        "offline": "ollama_unavailable", "missing_tag": "model_not_found",
        "provider_error": "probe_failed", "empty_reply": "empty_response", "wrong_reply_tag": "model_changed",
    }[failure]
    assert hub.routes.get_configured_slot("chat") == previous
    assert "PRIVATE" not in response.text
    if failure in {"provider_error", "empty_reply"}:
        payload = json.loads(hub.probe_requests[0].content)
        assert payload["model"] == "qwen3.5:4b" and payload["stream"] is False
        assert payload["messages"] == [{"role": "user", "content": "Reply with a short readiness token."}]
        assert all(0 < value <= 15 for value in hub.probe_requests[0].extensions["timeout"].values())
        assert "authorization" not in hub.probe_requests[0].headers
    report = (await hub.api.get("diagnostics")).json()
    assert "PRIVATE" not in str(report)
    assert report["last_trial"] == result


@pytest.mark.parametrize("change", ["tag", "digest", "slot", "model_id", "config", "runtime"])
async def test_trial_confirmation_is_bound_to_model_runtime_and_slot(hub, change, monkeypatch):
    previous = SlotConfig("chat", "openai", "https://provider.invalid/v1", "cloud-model", "cloud-secret")
    hub.routes.upsert_slot(previous)
    hub.tags.append("qwen3.5:4b")

    trial = await hub.api.post("trial", json={"model_id": LLM, "slot": "chat"})

    assert trial.status_code == 200 and trial.json()["ok"] is True
    assert hub.routes.get_configured_slot("chat") == previous
    assert "trial_id" in trial.json()
    body = {"model_id": LLM, "slot": "chat", "trial_id": trial.json()["trial_id"]}
    if change == "tag":
        hub.tags.remove("qwen3.5:4b")
    elif change == "digest":
        hub.digest = "new-model"
    elif change == "slot":
        body["slot"] = "memory"
    elif change == "model_id":
        body["model_id"] = "qwen3.5-2b"
    elif change == "runtime":
        monkeypatch.setattr(hardware, "OLLAMA_BASE_URL", "http://127.0.0.1:11435")
    else:
        previous = hub.routes.upsert_slot(SlotConfig("chat", "openai", model="edited"))
    confirm = await hub.api.post("confirm", json=body)

    assert confirm.status_code == 422
    assert hub.routes.get_configured_slot("chat") == previous
    assert "cloud-secret" not in confirm.text
    assert hub.routes.get_configured_slot("memory") is None


async def test_successful_trial_confirmation_can_restore_the_exact_previous_config(hub):
    previous = SlotConfig("chat", "openai", "https://provider.invalid/v1", "cloud-model", "cloud-secret", {"tenant": "test"})
    hub.routes.upsert_slot(previous)
    hub.tags.append("qwen3.5:4b")
    trial = (await hub.api.post("trial", json={"model_id": LLM, "slot": "chat"})).json()

    switched = await hub.api.post("confirm", json={
        "model_id": LLM, "slot": "chat", "trial_id": trial["trial_id"],
    })

    assert switched.status_code == 200
    assert switched.json() == {"activated": True, "model_id": LLM, "slots": ["chat"], "rollback_available": True}
    assert hub.routes.get_configured_slot("chat") == SlotConfig(
        "chat", "ollama", "http://127.0.0.1:11434/v1", "qwen3.5:4b", options={"local_model_id": LLM},
    )
    rollback = (await hub.api.get("status")).json()["rollback"]
    assert list(rollback) == ["chat"]

    restored = await hub.api.post("rollback", json={"slot": "chat", "rollback_id": rollback["chat"]})

    assert restored.status_code == 200 and restored.json() == {"restored": True, "slot": "chat"}
    assert hub.routes.get_configured_slot("chat") == previous
    assert (await hub.api.get("status")).json()["rollback"] == {}
    diagnostics = (await hub.api.get("diagnostics")).text
    assert "PRIVATE_PROBE_REPLY" not in diagnostics
    assert "cloud-secret" not in diagnostics


async def test_trial_ticket_is_single_use_under_duplicate_confirm_requests(hub):
    hub.tags.append("qwen3.5:4b")
    trial = (await hub.api.post("trial", json={"model_id": LLM, "slot": "chat"})).json()
    body = {"model_id": LLM, "slot": "chat", "trial_id": trial["trial_id"]}

    first, second = await asyncio.gather(hub.api.post("confirm", json=body), hub.api.post("confirm", json=body))

    assert sorted([first.status_code, second.status_code]) == [200, 422]
    assert hub.routes.get_configured_slot("chat").model == "qwen3.5:4b"


async def test_trial_memory_rollback_removes_only_binding_and_rejects_replays(hub):
    cloud = hub.routes.upsert_slot(SlotConfig("chat", "openai", model="cloud", api_key="SECRET"))
    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "memory"}
    trial = (await hub.api.post("trial", json=body)).json()
    assert hub.routes.get_configured_slot("memory") is None
    assert (await hub.api.post("confirm", json={**body, "trial_id": trial["trial_id"]})).is_success
    status = await hub.api.get("status")
    undo = {"slot": "memory", "rollback_id": status.json()["rollback"]["memory"]}
    assert status.headers["cache-control"] == "no-store"
    assert (await hub.api.post("rollback", json={**undo, "rollback_id": "old"})).status_code == 422
    assert hub.routes.get_slot("memory").model == "qwen3.5:4b"
    assert (await hub.api.post("rollback", json=undo)).is_success
    assert (await hub.api.post("rollback", json=undo)).status_code == 422
    assert hub.routes.get_configured_slot("memory") is None
    assert hub.routes.get_slot("memory") == hub.routes.get_slot("chat") == cloud


async def test_trial_rollback_never_overwrites_later_settings_or_exports_receipts(hub):
    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "chat"}
    trial = (await hub.api.post("trial", json=body)).json()
    assert (await hub.api.post("confirm", json={**body, "trial_id": trial["trial_id"]})).is_success
    undo = (await hub.api.get("status")).json()["rollback"]["chat"]
    report = (await hub.api.get("diagnostics")).text
    for private in (undo, trial["trial_id"], "PRIVATE_PROBE_REPLY", "synthetic-id", "readiness token", "127.0.0.1"):
        assert private not in report
    edited = hub.routes.upsert_slot(SlotConfig("chat", "openai", model="new", api_key="SECRET"))
    response = await hub.api.post("rollback", json={"slot": "chat", "rollback_id": undo})
    assert response.status_code == 422 and "SECRET" not in response.text
    assert hub.routes.get_slot("chat") == edited
    assert (await hub.api.get("status")).json()["rollback"] == {}


async def test_an_unsuccessful_retrial_revokes_the_old_confirmation(hub):
    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "chat"}
    ticket = (await hub.api.post("trial", json=body)).json()["trial_id"]
    hub.probe_error = True
    assert not (await hub.api.post("trial", json=body)).json()["ok"]
    assert (await hub.api.post("confirm", json={**body, "trial_id": ticket})).status_code == 422
    assert hub.routes.get_configured_slot("chat") is None


async def test_trial_cannot_be_mistaken_for_legacy_activation_or_override_runtime(hub):
    body = {"model_id": LLM, "slot": "chat"}
    assert (await hub.api.post("activate", json={**body, "action": "trial"})).status_code == 422
    for changes in ({"slot": "tts"}, {"model_id": TTS}, {"ollama_base_url": "http://other.invalid"}):
        assert (await hub.api.post("trial", json={**body, **changes})).status_code == 422
    assert hub.routes.get_configured_slot("chat") is None
    assert not hub.requests


async def test_trial_blocks_concurrent_probes_and_model_mutations(hub):
    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "chat"}
    hub.wait_probe = asyncio.Event()
    task = asyncio.create_task(hub.api.post("trial", json=body))
    try:
        await asyncio.wait_for(hub.probe_started.wait(), 2)
        assert (await hub.api.post("trial", json=body)).status_code == 422
        assert (await hub.api.delete(f"models/{LLM}")).status_code == 422
        assert (await hub.api.post("install", json={"model_id": LLM})).status_code == 422
        assert (await hub.api.post("activate", json={"model_id": LLM})).status_code == 422
    finally:
        hub.wait_probe.set()
        trial = await task
    assert trial.json()["ok"] and len(hub.probe_requests) == 1
    assert hub.routes.get_configured_slot("chat") is None


async def test_trial_rollback_does_not_reactivate_a_removed_local_model(hub):
    previous = {"model_id": "qwen3.5-2b", "slots": ["chat"]}
    assert (await hub.api.post("activate", json=previous)).is_success
    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "chat"}
    ticket = (await hub.api.post("trial", json=body)).json()["trial_id"]
    assert (await hub.api.post("confirm", json={**body, "trial_id": ticket})).is_success
    undo = (await hub.api.get("status")).json()["rollback"]["chat"]
    hub.tags.remove("qwen3.5:2b")
    assert (await hub.api.post("rollback", json={"slot": "chat", "rollback_id": undo})).status_code == 422
    assert hub.routes.get_slot("chat").model == "qwen3.5:4b"
    hub.tags.append("qwen3.5:2b")
    hub.digest = "replacement"
    assert (await hub.api.post("rollback", json={"slot": "chat", "rollback_id": undo})).status_code == 422
    assert hub.routes.get_slot("chat").model == "qwen3.5:4b"
    hub.digest = "synthetic-id"
    assert (await hub.api.post("rollback", json={"slot": "chat", "rollback_id": undo})).is_success
    assert hub.routes.get_slot("chat").model == "qwen3.5:2b"


async def test_trial_timeout_and_expiry_do_not_mutate_or_lock_the_slot(hub, monkeypatch):
    from app.local_ai import trials

    hub.tags.append("qwen3.5:4b")
    body = {"model_id": LLM, "slot": "memory"}
    hub.wait_probe = asyncio.Event()
    with monkeypatch.context() as short:
        short.setattr(trials, "PROBE_SECONDS", 0.05)
        response = await asyncio.wait_for(hub.api.post("trial", json=body), 2)
    assert response.json()["reason"] == "timeout" and "trial_id" not in response.json()
    hub.wait_probe.set()
    monkeypatch.setattr(trials, "TICKET_SECONDS", 0)
    ticket = (await hub.api.post("trial", json=body)).json()["trial_id"]
    assert (await hub.api.post("confirm", json={**body, "trial_id": ticket})).status_code == 422
    assert hub.routes.get_configured_slot("memory") is None


async def test_streamed_pull_reports_progress_persists_and_deletes(hub):
    partial, resume = asyncio.Event(), asyncio.Event()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"status":"pulling","completed":10,"total":40}\n'
            partial.set()
            await resume.wait()
            hub.tags.append("qwen3.5:4b")
            yield b'{"status":"success"}\n'

    hub.pull = Stream()
    job = (await hub.api.post("install", json={"model_id": LLM})).json()
    await asyncio.wait_for(partial.wait(), 3)
    assert json.loads(hub.requests[-1].content) == {"name": "qwen3.5:4b", "stream": True}
    status = (await hub.api.get("status")).json()
    assert status["jobs"][0]["progress"] == 25
    assert model(status, LLM)["status"] == "downloading"
    duplicate = (await hub.api.post("install", json={"model_id": LLM})).json()
    assert duplicate["job_id"] == job["job_id"]
    resume.set()
    result = await wait_for_job(hub.api, job["job_id"])
    assert result["status"] == "ready" and result["progress"] == 100
    assert model((await hub.api.get("status")).json(), LLM)["installed"]
    cloud = hub.routes.upsert_slot(SlotConfig("chat", "openai", model="cloud"))
    await hub.api.post("activate", json={"model_id": LLM, "slots": ["memory"]})
    assert hub.routes.get_slot("memory").provider == "ollama"
    with closing(hub.db.connect()) as conn:
        assert conn.execute("SELECT status FROM local_model_installs").fetchone()[0] == "installed"
        assert (await hub.api.delete(f"models/{LLM}")).json() == {"deleted": True, "model_id": LLM}
        assert not conn.execute("SELECT 1 FROM local_model_installs").fetchone()
    assert not model((await hub.api.get("status")).json(), LLM)["installed"]
    assert "qwen3.5:4b" not in hub.tags
    assert hub.routes.get_slot("memory") == hub.routes.get_slot("chat") == cloud


async def test_ollama_connection_error_is_actionable_and_never_installed(hub):
    hub.offline = True
    result = await install(hub.api, LLM)
    assert result["status"] == "failed"
    assert "https://ollama.com/download" in result["error"] and "安装" in result["error"]
    assert "winget install Ollama.Ollama" in result["error"]
    entry = model((await hub.api.get("status")).json(), LLM)
    assert not entry["installed"] and entry["status"] == "error"


@pytest.mark.parametrize("model_id, slot", [(TTS, "tts"), (STT, "stt")])
async def test_sherpa_extract_activate_and_delete(hub, tmp_path, model_id, slot):
    result = await install(hub.api, model_id)
    assert result["status"] == "ready", result
    status = (await hub.api.get("status")).json()
    path = Path(model(status, model_id)["local_path"])
    assert path.is_relative_to(tmp_path / "local-models" / model_id)
    assert (path / "model.onnx").read_bytes() == b"test"
    with closing(hub.db.connect()) as conn:
        row = conn.execute("SELECT * FROM local_model_installs").fetchone()
        assert row["size_bytes"] == 12 and row["local_path"] == str(path)
    body = {"model_id": model_id}
    assert (await hub.api.post("activate", json=body)).json()["slots"] == [slot]
    options = {"model_dir": str(path), "model_tag": CATALOG_BY_ID[model_id].model_tag}
    if slot == "tts":
        assert hub.routes.get_slot(slot).options["voice_id"] == "45"
        await hub.api.post("activate", json={**body, "voice_id": "50"})
        options["voice_id"] = "50"
    assert hub.routes.get_slot(slot) == SlotConfig(slot, "local_sherpa", model=model_id, options=options)
    status = (await hub.api.get("status")).json()
    assert status["active_routing"][f"{slot}_provider"] == "local_sherpa"
    assert model(status, model_id)["active_slots"] == [slot]
    assert (await hub.api.delete(f"models/{model_id}")).json()["deleted"]
    assert not path.exists()
    assert hub.routes.get_configured_slot(slot) is None
    with closing(hub.db.connect()) as conn:
        assert not conn.execute("SELECT 1 FROM local_model_installs").fetchone()


@pytest.mark.parametrize("unsafe", ["../evil", "nested/../../evil", "/absolute", r"C:\evil", r"..\evil", "link"])
async def test_unsafe_tar_members_are_rejected_without_publishing(hub, tmp_path, unsafe):
    hub.unsafe = unsafe
    job = await install(hub.api, TTS)
    assert job["status"] == "failed" and job["error"]
    assert not list(tmp_path.rglob("evil"))
    assert not (tmp_path / "local-models" / TTS).exists()
    assert not model((await hub.api.get("status")).json(), TTS)["installed"]


async def test_delete_refuses_an_untrusted_database_path(hub, tmp_path):
    outside = tmp_path / "other-data"
    outside.mkdir()
    with closing(hub.db.connect()) as conn, conn:
        conn.execute("INSERT INTO local_model_installs(model_id, kind, engine, status, local_path) "
                     "VALUES (?, 'tts', 'sherpa_onnx', 'installed', ?)", (TTS, str(outside)))
    assert (await hub.api.delete(f"models/{TTS}")).is_client_error
    assert outside.is_dir()


async def test_bad_job_model_and_missing_voice_install_are_not_routed(hub):
    assert (await hub.api.get("jobs/missing")).status_code == 404
    for action in ("install", "activate"):
        assert (await hub.api.post(action, json={"model_id": "unknown"})).is_client_error
    assert (await hub.api.post("activate", json={"model_id": STT})).is_client_error
    assert hub.routes.get_configured_slot("stt") is None


async def test_download_diagnostics_include_safe_install_state_without_paths_or_raw_errors(hub):
    hub.offline = True
    job = await install(hub.api, LLM)
    assert job["status"] == "failed"

    response = await hub.api.get("diagnostics")
    assert response.status_code == 200
    report = response.json()
    assert report["schema_version"] == 1
    assert report["hardware"]["ollama_running"] is False
    assert report["jobs"] == [{
        "model_id": LLM, "kind": "llm", "status": "failed", "progress": 0,
        "phase": "安装失败", "error_type": "RuntimeError",
    }]
    assert "local_path" not in str(report)
    assert "127.0.0.1" not in str(report)
    assert "not listening" not in str(report)
    assert response.headers["cache-control"] == "no-store"
    assert report["recent_events"][-1]["event"] == "model.install"
    assert report["recent_events"][-1]["status"] == "failed"


async def test_diagnostics_never_export_remote_progress_text_or_exception_names(hub):
    await hub.api.get("status")
    hub.manager._jobs[LLM] = {
        "model_id": LLM, "kind": "llm", "status": "downloading", "progress": 9,
        "message": "private-url/secret", "error": "private-path", "error_type": "private-id",
    }
    report = (await hub.api.get("diagnostics")).json()
    assert report["jobs"][0]["phase"] == "正在下载"
    assert "private" not in str(report)
    hub.manager._jobs[LLM]["status"] = "failed"
    assert "private" not in (await hub.api.get("diagnostics")).text


@pytest.mark.parametrize("kokoro", [True, False])
async def test_local_tts_detects_format_selects_speaker_and_encodes_pcm(monkeypatch, tmp_path, kokoro):
    (tmp_path / "model.onnx").touch()
    (tmp_path / "tokens.txt").touch()
    if kokoro:
        (tmp_path / "voices.bin").touch()

    class Engine:
        def __init__(self, config):
            cfg = config.model.kokoro if kokoro else config.model.vits
            assert Path(cfg.model) == tmp_path / "model.onnx"
            if kokoro:
                assert Path(cfg.voices) == tmp_path / "voices.bin"

        def generate(self, text, sid, speed=1.0):
            assert text == "你好" and sid == (45 if kokoro else 0)
            return SimpleNamespace(samples=[-0.5, 0, 0.5], sample_rate=24000)

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(
        OfflineTts=Engine, OfflineTtsConfig=SimpleNamespace, OfflineTtsModelConfig=SimpleNamespace,
        OfflineTtsKokoroModelConfig=SimpleNamespace, OfflineTtsVitsModelConfig=SimpleNamespace,
    ))
    tts = LocalSherpaTTSProvider(tmp_path, "auto", default_voice="45" if kokoro else "0")
    data, fmt = await tts.synthesize("你好", "zh-CN-XiaoxiaoNeural")
    assert fmt == "wav"
    with wave.open(io.BytesIO(data)) as wav:
        assert (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) == (1, 24000, 2)
        assert struct.unpack("<3h", wav.readframes(3)) == pytest.approx((-16384, 0, 16384), abs=1)


async def test_sensevoice_reads_pcm_and_prefers_quantized_model(monkeypatch, tmp_path):
    for name in ("tokens.txt", "model.onnx", "model.int8.onnx"):
        (tmp_path / name).touch()

    def accept(rate, samples):
        assert rate == 16000 and list(samples) == [-1.0, 0.0, 0.5]

    class Recognizer:
        @classmethod
        def from_sense_voice(cls, model, tokens, **kwargs):
            assert Path(model) == tmp_path / "model.int8.onnx"
            assert Path(tokens) == tmp_path / "tokens.txt"
            return cls()

        def create_stream(self):
            return SimpleNamespace(accept_waveform=accept)

        def decode_stream(self, stream):
            stream.result = SimpleNamespace(text="你好")

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OfflineRecognizer=Recognizer))
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(struct.pack("<3h", -32768, 0, 16384))
    stt = LocalSherpaSTTProvider(tmp_path, "sensevoice")
    assert await stt.transcribe(audio.getvalue()) == "你好"
    with pytest.raises(RuntimeError, match="WAV"):
        await stt.transcribe(b"webm")


async def test_voice_errors_are_lazy_and_descriptive(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "sherpa_onnx", None)
    tts = LocalSherpaTTSProvider(tmp_path, "auto")
    with pytest.raises(RuntimeError, match="sherpa_onnx"):
        await tts.synthesize("你好", "0")
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace())
    with pytest.raises(RuntimeError, match="模型"):
        await tts.synthesize("你好", "0")
