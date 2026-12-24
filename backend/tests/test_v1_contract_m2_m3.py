"""End-to-end v1 contract integration tests covering M2 watch room and M3 multi-persona co-watch."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


class _ContractLLM:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        if json_mode:
            return '{"memories": [], "taste_traits": []}'
        return "精彩的悬疑开场，节奏紧凑。"

    async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
        self.prompts.append(messages[0]["content"])
        if "阿澈" in messages[0]["content"]:
            yield "[emotion:thinking|gesture:nod] 镜头调度很克制。"
        else:
            yield "[emotion:amused|gesture:nod] 这一段伏笔埋得太妙了！"

    async def embed(self, text: str) -> list[float] | None:
        return None


_SRT_SAMPLE = (
    "1\n00:09:50,000 --> 00:09:58,000\n侦探刚推开书房的门。\n\n"
    "2\n00:10:02,000 --> 00:10:08,000\n隐藏剧透：管家才是幕后真凶。\n"
)


def test_v1_end_to_end_watch_room_spoiler_guard_multi_persona_and_diary(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><div id='root'></div>", encoding="utf-8")
    llm = _ContractLLM()
    app = create_app(
        Settings(data_dir=tmp_path / "data", api_token="v1-secret", static_dir=static_dir),
        llm_override=llm,
    )
    headers = {"Authorization": "Bearer v1-secret"}

    with TestClient(app) as client:
        health = client.get("/api/v1/health").json()
        assert health["capabilities"]["watch_ready"] is True
        assert health["capabilities"]["multi_persona_watch"] is True
        assert health["capabilities"]["tools_ready"] is True

        # Embed avatar SPA route serves index.html cleanly
        embed = client.get("/embed/avatar?persona_id=persona-default&bg=transparent")
        assert embed.status_code == 200 and "id='root'" in embed.text

        # Watch endpoints require Bearer auth
        assert client.get("/api/v1/watch/sessions").status_code == 401

        # Create M3 multi-persona co-watch session with full SRT
        created = client.post(
            "/api/v1/watch/sessions",
            headers=headers,
            json={
                "persona_id": "persona-default",
                "persona_ids": ["persona-default", "persona-male"],
                "client_type": "web_local",
                "media_ref": {"media_key": "tmdb:movie:42", "media_type": "movie", "title": "迷雾追踪", "year": 2025},
                "proactive_mode": "chatty",
                "subtitles_text": _SRT_SAMPLE,
                "subtitles_format": "srt",
            },
        )
        assert created.status_code == 201
        session = created.json()
        session_id = session["id"]
        assert [p["persona_id"] for p in session["participants"]] == ["persona-default", "persona-male"]

        # Strict spoiler guard at 10:00 (600_000ms) excludes 10:02 cue
        ctx = client.get(
            f"/api/v1/watch/sessions/{session_id}/context?position_ms=600000",
            headers=headers,
        )
        assert ctx.status_code == 200
        prompt_block = ctx.json()["prompt_block"]
        assert "侦探刚推开书房的门" in prompt_block
        assert "管家才是幕后真凶" not in prompt_block

        # Multi-persona room WS: state sync + turn-taking chat
        with client.websocket_connect(f"/ws/v1/watch/room/{session_id}?token=v1-secret") as ws:
            ws.send_json({
                "type": "watch.state",
                "id": "st-1",
                "ts": 1,
                "payload": {"watch_session_id": session_id, "position_ms": 600000, "duration_ms": 5400000, "is_playing": True},
            })
            ws.send_json({
                "type": "chat.send",
                "id": "turn-room-1",
                "ts": 2,
                "payload": {"text": "你们觉得凶手是谁？", "watch_session_id": session_id, "use_tools": False},
            })
            done_speakers: list[str] = []
            status_stages: list[str] = []
            while len(done_speakers) < 2:
                evt = ws.receive_json()
                if evt["type"] == "chat.status":
                    status_stages.append(evt["payload"]["stage"])
                elif evt["type"] == "chat.done":
                    done_speakers.append(evt["payload"]["persona_id"])
            assert done_speakers == ["persona-default", "persona-male"]
            assert "thinking" in status_stages

        # Prompts sent to both personas stayed spoiler-free
        assert len(llm.prompts) == 2
        assert all("侦探刚推开书房的门" in p and "管家才是幕后真凶" not in p for p in llm.prompts)

        # End watch session -> independent diaries + bond updates for both personas
        ended = client.post(
            f"/api/v1/watch/sessions/{session_id}/end",
            headers=headers,
            json={"status": "completed", "user_rating": 9.0, "notes": "反转太爽", "duration_watched_ms": 3600000},
        )
        assert ended.status_code == 200
        body = ended.json()
        assert len(body["diaries"]) == 2
        assert {d["persona_id"] for d in body["diaries"]} == {"persona-default", "persona-male"}
        assert {b["persona_id"] for b in body["bond_updates"]} == {"persona-default", "persona-male"}
        assert all(b["completed_titles_count"] >= 1 for b in body["bond_updates"])
