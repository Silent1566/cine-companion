# CineCompanion Milestone 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 搭建独立可运行的 CineCompanion（影伴）M1 版本：具备 PC 直跑与 Docker 容器部署能力、OpenAI/Ollama 多槽位模型路由、四层记忆与自然养成引擎、TMDB/豆瓣影视搜索推荐与三方打分、可插拔语音（默认 Edge-TTS）以及支持内置 3D 形象 + VRM/Live2D 导入的 React Web 伴侣端。

**Architecture:** 后端采用单进程 Python 3.12 + FastAPI + SQLite（WAL + FTS5 双字分词 + 纯 Python 余弦向量重排），通过统一 `/api/v1` REST 与 `/ws/v1/session/{persona_id}` WebSocket 协议对外提供服务；前端采用 React 19 + TypeScript + Vite + Three.js (`@pixiv/three-vrm`) + Live2D 渲染适配器，构建产物由后端单端口静态托管，为 M2 防剧透陪看与后期 `webhtv-pc` / WebHTV Android 接入预留完全一致的契约。

**Tech Stack:** Python 3.12 (`uv`), FastAPI, Uvicorn, Pydantic v2, httpx, edge-tts, pytest, pytest-asyncio, React 19, TypeScript 5, Vite, Tailwind CSS, Zustand, Three.js, `@pixiv/three-vrm`, Docker (`node:22-alpine` + `python:3.12-slim`).

**Spec:** `docs/superpowers/specs/2026-12-23-cine-companion-design.md`

## Global Constraints

- 仓库位置固定为 `C:\Users\Maple\orca\workspaces\cine-companion`，严禁修改 `webhtv-pc` 目录内任何文件。
- 后端 Python 版本声明 `>=3.12,<3.14`，Docker 运行镜像固定 `python:3.12-slim`，前端构建镜像固定 `node:22-alpine`。
- 存储仅依赖单文件 SQLite（开启 `PRAGMA journal_mode=WAL` 与 `PRAGMA foreign_keys=ON`）和本地 `./data` 目录，禁止引入外置数据库或需要本机 C++ 编译的向量扩展。
- 所有外部请求（OpenAI/Ollama、TMDB、豆瓣、Edge-TTS）在单测中必须通过协议接口注入假实现，测试零外网依赖且可离线全部通过。
- API 路径统一带 `/api/v1` 或 `/ws/v1` 前缀；`CINE_API_TOKEN` 非空时强制校验 `Authorization: Bearer <token>`（WebSocket 支持 `?token=`）。
- 严禁将受版权限制的商业 Live2D 模型打包入库；开箱形象使用零外网依赖的程序化 3D 形象，并开放 `.vrm` 与 Live2D `.zip` 用户导入。
- 所有 `MediaRef` 字段名与 `docs/superpowers/specs/2026-12-23-cine-companion-design.md` 第 5.1 节完全一致，确保后期直连 `webhtv-pc` 与 Android。

---

## File Structure Map (M1)

- `backend/pyproject.toml` — Python 3.12 依赖与 pytest 配置
- `backend/app/config.py` — 环境变量与 `./data` 路径配置 (`Settings`)
- `backend/app/auth.py` — Bearer Token 与本地回环鉴权 (`require_auth`, `verify_ws_token`)
- `backend/app/db/database.py` — SQLite 连接工厂与迁移执行器 (`Database`)
- `backend/app/db/migrations/001_initial.sql` — 12 张核心表与 `memories_fts` 虚表
- `backend/app/schemas/common.py` — `MediaRef`、`AvatarCommand`、`WsEnvelope` 与枚举定义
- `backend/app/llm/router.py` — 多槽位模型配置与路由 (`ModelRouter`, `SlotConfig`)
- `backend/app/llm/openai_client.py` — OpenAI/Ollama 兼容异步文本/流式/向量客户端 (`OpenAICompatClient`)
- `backend/app/memory/tokenizer.py` — 中英双字切分分词器 (`build_search_tokens`)
- `backend/app/memory/store.py` — 四层记忆存储与 FTS5+向量混合召回 (`MemoryStore`)
- `backend/app/memory/growth.py` — 关系阶段计算与里程碑评估 (`BondEngine`)
- `backend/app/memory/consolidator.py` — 异步记忆提炼、冲突覆盖与品味更新 (`MemoryConsolidator`)
- `backend/app/cine/adapters.py` — TMDB / 豆瓣元数据与外部评分适配器 (`TmdbAdapter`, `DoubanAdapter`, `CineCatalogService`)
- `backend/app/cine/recommender.py` — 结合品味画像的推荐与三方打分对比 (`CineRecommender`)
- `backend/app/voice/base.py` — `TTSProvider`、`STTProvider` 接口与文本分句器 (`split_sentences`)
- `backend/app/voice/providers.py` — `EdgeTTSProvider`、`OpenAIAudioProvider`、`CustomHttpTTSProvider` 与工厂
- `backend/app/avatar/director.py` — 情感标签解析与 `AvatarCommand` 生成 (`AvatarDirector`)
- `backend/app/avatar/assets.py` — 形象包存储与安全路径校验 (`AvatarAssetStore`)
- `backend/app/chat/orchestrator.py` — 对话主编排（记忆召回 + 影视上下文 + 流式生成 + 语音分句 + 情感指令 + 巩固触发）
- `backend/app/api/rest_personas.py` — `/api/v1/personas` 与 `/bond` 路由
- `backend/app/api/rest_memories.py` — `/api/v1/personas/{id}/memories`、`/diaries` 路由
- `backend/app/api/rest_cine.py` — `/api/v1/cine/*` 搜索/推荐/片单/打分路由
- `backend/app/api/rest_config.py` — `/api/v1/config/providers`、`/api/v1/avatars`、`/api/v1/voice/*` 路由
- `backend/app/api/ws_session.py` — `/ws/v1/session/{persona_id}` 实时双工路由
- `backend/app/main.py` — FastAPI 应用工厂 `create_app(settings)` 与静态前端托管
- `frontend/` — React 19 + TS + Vite 伴侣端（主舞台、VRM/Live2D 渲染器、语音播放与口型同步、推荐与打分页、共同回忆墙、设置中心）
- `scripts/start.ps1`, `scripts/start.sh`, `Dockerfile`, `docker-compose.yml`, `README.md` — PC 本地一键启动与 Docker 容器化部署

---

### Task 1: 后端工程骨架、配置鉴权与 SQLite 迁移底座

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/app/__init__.py`
- Create: `backend/app/config.py`
- Create: `backend/app/auth.py`
- Create: `backend/app/db/__init__.py`
- Create: `backend/app/db/migrations/001_initial.sql`
- Create: `backend/app/db/database.py`
- Create: `backend/app/schemas/__init__.py`
- Create: `backend/app/schemas/common.py`
- Create: `backend/app/main.py`
- Test: `backend/tests/test_db_and_health.py`

**Interfaces:**
- Consumes: 无（首任务）。
- Produces:
  - `Settings(data_dir: Path, api_token: str | None, host: str, port: int)`
  - `Database(db_path: Path)` with `.initialize() -> None`, `.connect() -> sqlite3.Connection`
  - `MediaRef`, `AvatarCommand`, `WsEnvelope` Pydantic v2 models
  - `create_app(settings: Settings | None = None) -> FastAPI`
  - `require_auth` FastAPI dependency & `verify_ws_token(token: str | None, settings: Settings) -> bool`

- [ ] **Step 1: 创建 `backend/pyproject.toml` 并编写首个失败测试 `backend/tests/test_db_and_health.py`**

```toml
[project]
name = "cine-companion-backend"
version = "0.1.0"
requires-python = ">=3.12,<3.14"
dependencies = [
  "fastapi>=0.115.0",
  "uvicorn[standard]>=0.32.0",
  "pydantic>=2.9.0",
  "httpx>=0.27.2",
  "edge-tts>=6.1.12",
  "python-multipart>=0.0.12",
  "pillow>=10.4.0",
]

[dependency-groups]
dev = [
  "pytest>=8.3.0",
  "pytest-asyncio>=0.24.0",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

```python
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.db.database import Database
from app.main import create_app


def test_database_initializes_all_tables_and_fts(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'virtual table')"
        ).fetchall()
    names = {row[0] for row in rows}
    expected = {
        "personas", "messages", "memories", "memories_fts",
        "watch_sessions", "watch_diaries", "media_items",
        "user_ratings", "taste_traits", "bond_milestones",
        "avatar_assets", "provider_configs",
    }
    assert expected.issubset(names)


def test_health_endpoint_respects_bearer_token(tmp_path: Path) -> None:
    app = create_app(Settings(data_dir=tmp_path, api_token="secret-token"))
    client = TestClient(app)
    unauth = client.get("/api/v1/health")
    assert unauth.status_code == 200
    assert unauth.json()["auth_required"] is True
    denied = client.get("/api/v1/auth/check")
    assert denied.status_code == 401
    allowed = client.get(
        "/api/v1/auth/check",
        headers={"Authorization": "Bearer secret-token"},
    )
    assert allowed.status_code == 200
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_db_and_health.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app'`

- [ ] **Step 3: 实现配置、鉴权、完整 `001_initial.sql`、数据库迁移器、共享 Schema 与 `create_app`**

在 `backend/app/db/migrations/001_initial.sql` 中创建 Spec 第 3.2 节列出的全部 12 张表与 `memories_fts` 虚表，并内置默认程序化 3D 形象资产记录 (`builtin-default-3d`) 与默认伴侣角色 (`persona-default`)；在 `backend/app/main.py` 中注册 `GET /api/v1/health` 与 `GET /api/v1/auth/check`。

- [ ] **Step 4: 运行测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest tests/test_db_and_health.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/pyproject.toml backend/app backend/tests/test_db_and_health.py
git commit -m "feat(backend): scaffold FastAPI app, auth, schemas, and SQLite migrations"
```

---

### Task 2: 多槽位模型路由与 OpenAI/Ollama 兼容异步客户端

**Files:**
- Create: `backend/app/llm/__init__.py`
- Create: `backend/app/llm/router.py`
- Create: `backend/app/llm/openai_client.py`
- Create: `backend/app/api/__init__.py`
- Create: `backend/app/api/rest_config.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_llm_router.py`

**Interfaces:**
- Consumes: `Database`, `Settings`, `require_auth`
- Produces:
  - `SlotConfig(slot: str, provider: str, base_url: str, model: str, api_key: str, options: dict)`
  - `LLMClient` Protocol (`complete(slot, messages, json_mode=False) -> str`, `stream(slot, messages) -> AsyncIterator[str]`, `embed(text) -> list[float] | None`)
  - `ModelRouter(db: Database, settings: Settings)` with `.get_slot(slot) -> SlotConfig`, `.upsert_slot(cfg) -> SlotConfig`, `.list_redacted() -> list[dict]`
  - `OpenAICompatClient(router: ModelRouter, http_client: httpx.AsyncClient | None = None)`

- [ ] **Step 1: 编写模型槽位路由、Key 脱敏及流式 SSE 解析测试 `backend/tests/test_llm_router.py`**

```python
from pathlib import Path
import httpx
import pytest
from app.config import Settings
from app.db.database import Database
from app.llm.openai_client import OpenAICompatClient
from app.llm.router import ModelRouter, SlotConfig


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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_llm_router.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.llm'`

- [ ] **Step 3: 实现 `ModelRouter`、`OpenAICompatClient`（支持流式取消与槽位回退：`memory` 未配时回退 `chat`）与 `GET/PUT /api/v1/config/providers`**

- [ ] **Step 4: 运行测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest tests/test_llm_router.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/llm backend/app/api/rest_config.py backend/app/main.py backend/tests/test_llm_router.py
git commit -m "feat(llm): add multi-slot model router and OpenAI/Ollama streaming client"
```

---

### Task 3: 四层记忆存储（FTS5+向量混合召回）、自然养成引擎与异步巩固器

**Files:**
- Create: `backend/app/memory/__init__.py`
- Create: `backend/app/memory/tokenizer.py`
- Create: `backend/app/memory/store.py`
- Create: `backend/app/memory/growth.py`
- Create: `backend/app/memory/consolidator.py`
- Create: `backend/app/api/rest_personas.py`
- Create: `backend/app/api/rest_memories.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_memory_and_growth.py`

**Interfaces:**
- Consumes: `Database`, `LLMClient`, `require_auth`
- Produces:
  - `MemoryStore(db: Database)` with `.add_memory(...) -> dict`, `.recall(persona_id, query, media_ref_key=None, query_embedding=None, limit=8) -> list[dict]`, `.supersede(old_id, new_id) -> None`, `.upsert_taste_trait(...) -> dict`, `.create_diary(...) -> dict`
  - `BondEngine(db: Database)` with `.evaluate(persona_id) -> dict` (计算 `bond_stage` 与解锁新 `bond_milestones`)
  - `MemoryConsolidator(db: Database, store: MemoryStore, bond: BondEngine, llm: LLMClient)` with `async .consolidate_messages(persona_id, session_id) -> dict`

- [ ] **Step 1: 编写中文混合召回、旧记忆覆盖、关系阶段升级与巩固器测试 `backend/tests/test_memory_and_growth.py`**

```python
from pathlib import Path
import json
import pytest
from app.db.database import Database
from app.memory.consolidator import MemoryConsolidator
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore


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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_memory_and_growth.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.memory'`

- [ ] **Step 3: 实现 `tokenizer.py`、`MemoryStore`、`BondEngine`、`MemoryConsolidator` 及 `rest_personas.py` / `rest_memories.py`**

实现中文双字切分 + FTS5 检索 + 纯 Python 余弦向量重排 + `media_ref_key` 加权 + 四阶段关系阈值（`acquaintance` / `watch_buddy` / `close_friend` / `soulmate_critic`）与里程碑记录（`first_memory`、`first_watch_complete`、`three_titles_buddy`、`ten_titles_friend`）。

- [ ] **Step 4: 运行测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest tests/test_memory_and_growth.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/memory backend/app/api/rest_personas.py backend/app/api/rest_memories.py backend/app/main.py backend/tests/test_memory_and_growth.py
git commit -m "feat(memory): implement 4-layer memory recall, bond evolution, and async consolidation"
```

---

### Task 4: 影视元数据适配器（TMDB/豆瓣）、个性化推荐与三方打分对比

**Files:**
- Create: `backend/app/cine/__init__.py`
- Create: `backend/app/cine/adapters.py`
- Create: `backend/app/cine/recommender.py`
- Create: `backend/app/api/rest_cine.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_cine_tools.py`

**Interfaces:**
- Consumes: `Database`, `MemoryStore`, `LLMClient`, `MediaRef`, `require_auth`
- Produces:
  - `CineCatalogService(db, tmdb_adapter, douban_adapter)` with `async .search(query, media_type=None) -> list[dict]`, `.upsert_media_status(media_ref, watch_status, external_ratings=None) -> dict`
  - `CineRecommender(db, memory_store, catalog, llm)` with `async .recommend(persona_id, mood_prompt, limit=5) -> list[dict]`, `async .submit_rating(persona_id, media_ref, user_score, user_note, season=None, episode=None) -> dict`

- [ ] **Step 1: 编写单源降级搜索、过滤已看推荐与三方打分对照测试 `backend/tests/test_cine_tools.py`**

```python
from pathlib import Path
import json
import pytest
from app.cine.adapters import CineCatalogService
from app.cine.recommender import CineRecommender
from app.db.database import Database
from app.memory.store import MemoryStore
from app.schemas.common import MediaRef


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
    assert card["user_score"] == 9.5
    assert card["companion_score"] == 9.2
    assert card["external_ratings"]["douban"] == 9.7
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_cine_tools.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.cine'`

- [ ] **Step 3: 实现 `TmdbAdapter`、`DoubanAdapter`、`CineCatalogService`、`CineRecommender` 与 `rest_cine.py`**

- [ ] **Step 4: 运行测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest tests/test_cine_tools.py -v`
Expected: 1 passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/cine backend/app/api/rest_cine.py backend/app/main.py backend/tests/test_cine_tools.py
git commit -m "feat(cine): add TMDB/Douban search fallback, taste recommender, and 3-way ratings"
```

---

### Task 5: 可插拔语音管线（Edge-TTS / OpenAI / 自定义 HTTP）与虚拟形象资产管理

**Files:**
- Create: `backend/app/voice/__init__.py`
- Create: `backend/app/voice/base.py`
- Create: `backend/app/voice/providers.py`
- Create: `backend/app/avatar/__init__.py`
- Create: `backend/app/avatar/director.py`
- Create: `backend/app/avatar/assets.py`
- Modify: `backend/app/api/rest_config.py`
- Test: `backend/tests/test_voice_and_avatar.py`

**Interfaces:**
- Consumes: `Database`, `Settings`, `ModelRouter`, `AvatarCommand`
- Produces:
  - `split_sentences(buffer: str) -> tuple[list[str], str]`
  - `TTSProvider` Protocol (`async synthesize(text: str, voice: str) -> tuple[bytes, str]`) + `VoiceService`
  - `AvatarDirector.parse_reply(raw_text: str) -> tuple[str, AvatarCommand]`（剥离模型输出的情感标签 `[emotion:amused]` 并映射为标准 `AvatarCommand`）
  - `AvatarAssetStore(db, assets_dir)` with `.import_vrm(...) -> dict`, `.import_live2d_zip(...) -> dict`（严防 Zip Slip 路径穿越）

- [ ] **Step 1: 编写分句、情感指令解析与防路径穿越 Live2D/VRM 导入测试 `backend/tests/test_voice_and_avatar.py`**

```python
import io
import zipfile
from pathlib import Path
import pytest
from app.avatar.assets import AvatarAssetStore
from app.avatar.director import AvatarDirector
from app.db.database import Database
from app.voice.base import split_sentences


def test_sentence_splitter_and_avatar_director() -> None:
    ready, tail = split_sentences("这反转太绝了！你猜到凶手了吗？其实我")
    assert ready == ["这反转太绝了！", "你猜到凶手了吗？"]
    assert tail == "其实我"
    clean, cmd = AvatarDirector.parse_reply("[emotion:surprised|gesture:lean_in] 卧槽真是他！")
    assert clean == "卧槽真是他！"
    assert cmd.emotion == "surprised"
    assert cmd.gesture == "lean_in"


def test_avatar_zip_rejects_path_traversal(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = AvatarAssetStore(db, tmp_path / "avatars")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    with pytest.raises(ValueError, match="unsafe path"):
        store.import_live2d_zip("bad-pack", buf.getvalue())
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_voice_and_avatar.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: 实现语音分句、Edge-TTS/OpenAI/CustomHTTP 适配器、`AvatarDirector` 与 `AvatarAssetStore`（并在 `/api/v1/avatars` 和 `/api/v1/voice/*` 暴露）**

- [ ] **Step 4: 运行测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest tests/test_voice_and_avatar.py -v`
Expected: 2 passed

- [ ] **Step 5: 提交**

```bash
git add backend/app/voice backend/app/avatar backend/app/api/rest_config.py backend/tests/test_voice_and_avatar.py
git commit -m "feat(voice-avatar): add pluggable TTS/STT, emotion director, and safe VRM/Live2D asset store"
```

---

### Task 6: 对话主编排与统一实时双工 WebSocket 会话（含防剧透进度讨论与语音打断）

**Files:**
- Create: `backend/app/chat/__init__.py`
- Create: `backend/app/chat/orchestrator.py`
- Create: `backend/app/api/ws_session.py`
- Modify: `backend/app/main.py`
- Test: `backend/tests/test_ws_chat_orchestrator.py`

**Interfaces:**
- Consumes: `MemoryStore`, `BondEngine`, `MemoryConsolidator`, `LLMClient`, `VoiceService`, `AvatarDirector`, `verify_ws_token`
- Produces:
  - `ChatOrchestrator` with `async .handle_chat_turn(persona_id, session_id, text, request_tts, episode_progress, emit, cancel_event) -> dict`
  - WebSocket endpoint `/ws/v1/session/{persona_id}` handling `chat.send` and `audio.interrupt`, emitting `chat.delta`, `avatar.command`, `voice.chunk`, `chat.done`, `memory.updated`

- [ ] **Step 1: 编写 WebSocket 流式对话、TTS 分片推送与 `audio.interrupt` 中断测试 `backend/tests/test_ws_chat_orchestrator.py`**

```python
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


class FakeStreamLLM:
    async def stream(self, slot: str, messages: list[dict]):
        yield "[emotion:happy|gesture:nod] "
        yield "晚上好！"
        yield "今晚想看悬疑片吗？"

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        return '{"memories": [], "taste_traits": [], "supersede_ids": []}'

    async def embed(self, text: str) -> list[float] | None:
        return None


class FakeTTS:
    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        return (b"FAKE_MP3_" + text.encode("utf-8"), "mp3")


def test_ws_chat_streams_text_avatar_and_tts_chunks(tmp_path: Path) -> None:
    app = create_app(
        Settings(data_dir=tmp_path, api_token="tok"),
        llm_override=FakeStreamLLM(),
        tts_override=FakeTTS(),
    )
    client = TestClient(app)
    with client.websocket_connect("/ws/v1/session/persona-default?token=tok") as ws:
        ws.send_json({
            "type": "chat.send", "id": "m1", "ts": 1,
            "payload": {"text": "你好", "request_tts": True},
        })
        events = []
        while True:
            msg = ws.receive_json()
            events.append(msg)
            if msg["type"] == "chat.done":
                break
    types = [e["type"] for e in events]
    assert "avatar.command" in types
    assert "voice.chunk" in types
    done = next(e for e in events if e["type"] == "chat.done")
    assert "晚上好！今晚想看悬疑片吗？" == done["payload"]["full_text"]
    assert done["payload"]["emotion"] == "happy"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_ws_chat_orchestrator.py -v`
Expected: FAIL with WebSocket 404 or missing `llm_override` parameter

- [ ] **Step 3: 实现 `ChatOrchestrator`（自动注入人设 + 关系阶段语气 + Top-8 记忆 + 品味画像 + 可选防剧透集数边界）与 `ws_session.py`（支持每连接活跃 turn 取消）**

- [ ] **Step 4: 运行全部后端测试验证通过**

Run: `uv --directory backend run --python 3.12 pytest -v`
Expected: All backend tests pass (0 failed)

- [ ] **Step 5: 提交**

```bash
git add backend/app/chat backend/app/api/ws_session.py backend/app/main.py backend/tests/test_ws_chat_orchestrator.py
git commit -m "feat(chat): implement realtime WS orchestrator with streaming TTS, avatar commands, and interruption"
```

---

### Task 7: React 伴侣前端（虚拟形象舞台 VRM/Live2D + 实时语音口型 + 影视推荐打分 + 回忆墙 + 配置中心）

**Files:**
- Create: `frontend/package.json`
- Create: `frontend/tsconfig.json`
- Create: `frontend/vite.config.ts`
- Create: `frontend/index.html`
- Create: `frontend/src/api/client.ts`
- Create: `frontend/src/stores/appStore.ts`
- Create: `frontend/src/avatar/AvatarStage.tsx`
- Create: `frontend/src/avatar/ProceduralCompanion.ts`
- Create: `frontend/src/avatar/VrmRenderer.ts`
- Create: `frontend/src/avatar/Live2DRenderer.ts`
- Create: `frontend/src/voice/AudioPlayer.ts`
- Create: `frontend/src/voice/SpeechInput.ts`
- Create: `frontend/src/pages/CompanionStagePage.tsx`
- Create: `frontend/src/pages/CineHubPage.tsx`
- Create: `frontend/src/pages/MemoryWallPage.tsx`
- Create: `frontend/src/pages/SettingsPage.tsx`
- Create: `frontend/src/App.tsx`
- Create: `frontend/src/main.tsx`
- Test: `frontend/src/api/client.test.ts`

**Interfaces:**
- Consumes: `/api/v1/*` REST 端点与 `/ws/v1/session/{persona_id}` WebSocket 协议。
- Produces: 打包至 `backend/static/` 的完整前端应用，支持：日常文字/语音对话（含打断）、音频电平驱动口型、内置程序化 3D 形象 + 自定义 VRM/Live2D 导入、多伴侣切换、影视搜索/推荐/三方打分、共同回忆墙与记忆增删改、模型槽位/语音/Token 设置。

- [ ] **Step 1: 初始化前端工程与协议单测 `frontend/src/api/client.test.ts`**

```ts
import { describe, expect, it } from "vitest";
import { buildWsUrl, buildAuthHeaders } from "./client";

describe("client protocol helpers", () => {
  it("attaches bearer token for REST and query token for WS", () => {
    expect(buildAuthHeaders("abc")).toEqual({ Authorization: "Bearer abc" });
    expect(buildAuthHeaders("")).toEqual({});
    expect(buildWsUrl("http://127.0.0.1:8765", "p1", "abc")).toBe(
      "ws://127.0.0.1:8765/ws/v1/session/p1?token=abc"
    );
  });
});
```

- [ ] **Step 2: 安装前端依赖并运行测试确认初始失败**

Run: `pnpm --dir frontend install && pnpm --dir frontend test -- --run`
Expected: FAIL because `src/api/client.ts` does not exist yet

- [ ] **Step 3: 实现 API/WS 客户端、AudioPlayer（Web Audio 播放队列 + RMS 口型振幅 + 立即打断）、AvatarStage（默认程序化 3D + `@pixiv/three-vrm` + Live2D 适配）及 4 个核心页面**

- [ ] **Step 4: 运行类型检查、单测与生产构建（输出到 `backend/static`）**

Run: `pnpm --dir frontend run typecheck && pnpm --dir frontend test -- --run && pnpm --dir frontend run build`
Expected: typecheck 0 errors, tests pass, `backend/static/index.html` generated

- [ ] **Step 5: 提交**

```bash
git add frontend
git commit -m "feat(frontend): build companion stage with VRM/Live2D avatar, voice playback, cine hub, and memory wall"
```

---

### Task 8: PC 一键启动脚本、Docker 多阶段构建与端到端冒烟验证

**Files:**
- Create: `Dockerfile`
- Create: `docker-compose.yml`
- Create: `.env.example`
- Create: `.gitignore`
- Create: `scripts/start.ps1`
- Create: `scripts/start.sh`
- Create: `README.md`
- Modify: `backend/app/main.py`（挂载 `backend/static/` SPA fallback，不劫持 `/api/*` 与 `/ws/*`）
- Test: `backend/tests/test_static_spa.py`

**Interfaces:**
- Consumes: 全部后端路由 + `backend/static/` 构建产物。
- Produces: PC 本地直跑入口 (`scripts/start.ps1`, `scripts/start.sh`) 与单命令 Docker 部署 (`docker compose up -d`)。

- [ ] **Step 1: 编写静态前端托管与 API 路由隔离测试 `backend/tests/test_static_spa.py`**

```python
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


def test_spa_serves_index_without_hijacking_api_404(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<!doctype html><div id='root'></div>", encoding="utf-8")
    app = create_app(Settings(data_dir=tmp_path, static_dir=static_dir))
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert "<div id='root'>" in client.get("/memory-wall").text
    assert client.get("/api/v1/nonexistent").status_code == 404
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv --directory backend run --python 3.12 pytest tests/test_static_spa.py -v`
Expected: FAIL because `Settings` lacks `static_dir` or SPA mount

- [ ] **Step 3: 实现 SPA 托管、多阶段 `Dockerfile`、`docker-compose.yml`、`scripts/start.ps1`、`scripts/start.sh`、`.env.example` 与 `README.md`**

- [ ] **Step 4: 运行全量后端测试、前端构建与启动冒烟验证**

Run: `uv --directory backend run --python 3.12 pytest -v`
Expected: All tests pass; starting uvicorn serves `/` (200) and `/api/v1/health` (200).

- [ ] **Step 5: 提交**

```bash
git add Dockerfile docker-compose.yml .env.example .gitignore scripts README.md backend/app/main.py backend/tests/test_static_spa.py
git commit -m "chore(deploy): add PC quick-start scripts, multi-stage Dockerfile, and SPA hosting"
```

---

## 后续里程碑衔接（M2 / M3 预告，待 M1 验收后另建计划）

- **M2 计划（`2026-12-23-cine-companion-m2-plan.md`）**：服务端 `watch/spoiler_guard.py` + `watch/session.py` + `watch/proactive.py`、前端本地放映室（HTML5 Video + SRT/ASS）+ `getDisplayMedia` 屏幕捕获与 8×8 aHash 帧差抽样、弹幕层、完播自动生成 `watch_diaries`、前端 VAD 静音检测连续语音打断。
- **M3 计划（`2026-12-23-cine-companion-m3-plan.md`）**：多角色同房间陪看编排、标准 MCP Client 外部影视工具桥、`/embed/avatar` 极简 WebView 嵌入页，以及面向 `webhtv-pc`（Flutter）与 WebHTV Android 的 `v1` Client 接入指南与示例。
