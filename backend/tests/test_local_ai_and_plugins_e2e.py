"""End-to-end integration tests for Local AI Hub and DSH-style Plugin Ecosystem inside create_app()."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


class _CaptureLLM:
    def __init__(self) -> None:
        self.system_prompts: list[str] = []

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        return '{"memories": [], "taste_traits": []}' if json_mode else "ok"

    async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
        self.system_prompts.append(messages[0]["content"])
        yield "[emotion:happy|gesture:nod] 插件和本地模型都已就绪！"

    async def embed(self, text: str) -> list[float] | None:
        return None


def test_create_app_wires_local_ai_and_plugin_ecosystem_end_to_end(tmp_path: Path) -> None:
    llm = _CaptureLLM()
    app = create_app(
        Settings(data_dir=tmp_path / "data", api_token="eco-secret"),
        llm_override=llm,
    )
    headers = {"Authorization": "Bearer eco-secret"}

    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["capabilities"]["local_ai_ready"] is True
        assert health["capabilities"]["plugins_ready"] is True

        assert client.get("/api/v1/local-ai/status").status_code == 401
        assert client.get("/api/v1/local-ai/diagnostics").status_code == 401
        assert client.get("/api/v1/plugins").status_code == 401

        local_status = client.get("/api/v1/local-ai/status", headers=headers)
        assert local_status.status_code == 200
        model_ids = {m["id"] for m in local_status.json()["models"]}
        assert {"qwen3.5-2b", "qwen3.5-4b", "qwen3.5-9b", "qwen4-35b-a3b", "tts-kokoro-v1.1", "stt-sensevoice-int8"}.issubset(model_ids)

        act = client.post(
            "/api/v1/local-ai/activate",
            headers=headers,
            json={"model_id": "qwen3.5-4b", "slots": ["memory"]},
        )
        assert act.status_code == 200 and act.json()["activated"] is True
        assert app.state.model_router.get_slot("memory").model == "qwen3.5:4b"

        catalog = client.get("/api/v1/plugins/catalog", headers=headers).json()["catalog"]
        assert {"cinema-trivia", "director-persona-pack", "bangumi-acg-source"}.issubset({item["id"] for item in catalog})

        inst = client.post("/api/v1/plugins/install", headers=headers, json={"catalog_id": "cinema-trivia", "enable": True})
        assert inst.status_code in (200, 201)
        tools_res = client.get("/api/v1/mcp/tools?refresh=true", headers=headers).json()
        assert "plugin__cinema-trivia__get_cinema_trivia" in [t["qualified_name"] for t in tools_res["tools"]]

        inst_p = client.post("/api/v1/plugins/install", headers=headers, json={"catalog_id": "director-persona-pack", "enable": True})
        assert inst_p.status_code in (200, 201)
        personas = client.get("/api/v1/personas", headers=headers).json()
        assert any(p["id"] == "plugin-persona-laozhou" for p in personas)

        with client.websocket_connect("/ws/v1/session/persona-default?token=eco-secret") as ws:
            ws.send_json({
                "type": "chat.send",
                "id": "eco-turn-1",
                "ts": 1,
                "payload": {"text": "聊聊星际穿越的拍摄幕后", "use_tools": False},
            })
            while True:
                evt = ws.receive_json()
                if evt["type"] == "chat.done":
                    break
        assert len(llm.system_prompts) == 1
        assert "已启用插件提供的补充上下文" in llm.system_prompts[0]
        response = client.get("/api/v1/local-ai/diagnostics", headers=headers)
        assert response.status_code == 200
        assert response.json()["recent_events"][-1]["event"] == "chat.done"
        assert "星际穿越" not in response.text and "eco-turn-1" not in response.text


def test_diagnostic_log_keeps_only_recent_safe_timing_fields() -> None:
    from app.diagnostics import DiagnosticLog

    log = DiagnosticLog()
    for _ in range(100):
        log.websocket("chat.status", {"stage": "thinking", "turn_id": "private-id"})
    log.websocket("tool.call", {
        "tool_name": "web_search", "status": "error", "duration_ms": 123,
        "server_name": "private-server", "summary": "private-response", "arguments": {"q": "private-query"},
    })
    log.websocket("watch.vision", {
        "status": "ready", "duration_ms": 567, "watch_session_id": "private-session",
        "image_base64": "private-image", "visual_note": "private-text",
    })
    log.websocket("watch.vision", {"status": "private-failure"})
    log.websocket("chat.delta", {"delta": "private-text"})
    rows = log.snapshot()
    assert len(rows) == 100 and "private" not in str(rows)
    assert rows[-2].pop("at") and rows[-1].pop("at")
    assert rows[-2] == {"event": "tool.call", "status": "error", "kind": "web", "duration_ms": 123}
    assert rows[-1] == {"event": "watch.vision", "status": "ready", "duration_ms": 567}
