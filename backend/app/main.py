from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.routing import Match, Route
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    rest_cine,
    rest_config,
    rest_film,
    rest_local_ai,
    rest_mcp,
    rest_memories,
    rest_personas,
    rest_plugins,
    rest_watch,
    ws_session,
)
from app.auth import require_auth
from app.avatar.assets import AvatarAssetStore
from app.chat.orchestrator import ChatOrchestrator
from app.cine.adapters import CineCatalogService, DoubanAdapter, TmdbAdapter
from app.cine.film_store import FilmStore
from app.cine.recommender import CineRecommender
from app.config import Settings
from app.db.database import Database
from app.llm.openai_client import OpenAICompatClient
from app.llm.router import SLOTS, LLMClient, ModelRouter
from app.local_ai.manager import LocalModelManager
from app.local_ai.film import FilmLocal
from app.watch.film import FilmKnowledge
from app.mcp.manager import McpToolManager
from app.mcp.store import McpServerStore
from app.memory.consolidator import MemoryConsolidator
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.plugins.manager import PluginManager
from app.voice.base import STTProvider, TTSProvider
from app.voice.providers import VoiceService
from app.watch.session import WatchSessionService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    llm_override: LLMClient | None = None,
    tts_override: TTSProvider | None = None,
    stt_override: STTProvider | None = None,
) -> FastAPI:
    settings = settings or Settings()
    if settings.host == "0.0.0.0" and not settings.api_token:
        logger.warning("Listening on 0.0.0.0 without authentication. Set CINE_API_TOKEN.")

    db = Database(settings.data_dir / "cine.db")
    db.initialize()
    model_router = ModelRouter(db, settings)
    local_ai_manager = LocalModelManager(db, model_router, settings.data_dir)
    plugin_manager = PluginManager(db, settings.data_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await film.close()
            await local_ai_manager.aclose()

    app = FastAPI(title="CineCompanion", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.model_router = model_router
    app.state.local_ai_manager = local_ai_manager
    app.state.diagnostic_log = local_ai_manager.event_log
    app.state.plugin_manager = plugin_manager
    voice_service = VoiceService(
        model_router, tts_override=tts_override, stt_override=stt_override,
        plugin_manager=plugin_manager,
    )
    app.state.voice_service = voice_service
    app.state.avatar_store = AvatarAssetStore(db, settings.data_dir / "assets" / "avatars")
    llm_client = llm_override or OpenAICompatClient(model_router)
    app.state.llm_client = llm_client
    cine_catalog = CineCatalogService(db, TmdbAdapter(model_router), DoubanAdapter(model_router), plugins=plugin_manager)
    app.state.cine_catalog = cine_catalog
    film = app.state.film = FilmKnowledge(FilmStore(db), FilmLocal(), cine_catalog)
    mcp_store = McpServerStore(db)
    mcp_manager = McpToolManager(mcp_store, cine_catalog=cine_catalog, plugin_manager=plugin_manager)
    app.state.mcp_store = mcp_store
    app.state.mcp_manager = mcp_manager
    memory_store = MemoryStore(db)
    bond_engine = BondEngine(db)
    app.state.memory_store = memory_store
    app.state.cine_recommender = CineRecommender(
        db, memory_store, cine_catalog, llm_client,
    )
    app.state.bond_engine = bond_engine
    consolidator = MemoryConsolidator(
        db, memory_store, bond_engine, llm_client,
    )
    app.state.consolidator = consolidator
    watch_service = WatchSessionService(
        db, memory_store, bond_engine, consolidator=consolidator, llm_client=llm_client,
        film=film,
    )
    app.state.watch_service = watch_service
    app.state.chat_orchestrator = ChatOrchestrator(
        db, memory_store, bond_engine, consolidator, llm_client, voice_service,
        tool_manager=mcp_manager,
        watch_service=watch_service,
        film=film,
        plugin_manager=plugin_manager,
    )
    app.include_router(rest_config.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_config.files_router)
    app.include_router(rest_local_ai.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_mcp.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_plugins.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_cine.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_film.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_personas.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_memories.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_watch.router, dependencies=[Depends(require_auth)])
    app.include_router(ws_session.router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.get("/api/v1/health")
    def health() -> dict:
        return {
            "version": app.version,
            "status": "ok",
            "auth_required": bool(settings.api_token),
            "capabilities": {
                "sqlite": True, "fts5": True, "tts_ready": True,
                "tools_ready": True,
                "watch_ready": True,
                "multi_persona_watch": True,
                "local_ai_ready": True,
                "plugins_ready": True,
                "mcp_enabled_count": sum(1 for item in mcp_store.list_servers() if item.enabled),
                "plugins_enabled_count": sum(1 for item in plugin_manager.list_installed() if item.enabled),
                **{f"{slot}_configured": model_router.is_configured(slot) for slot in SLOTS},
            },
        }

    @app.get("/api/v1/auth/check", dependencies=[Depends(require_auth)])
    def auth_check() -> dict[str, bool]:
        return {"ok": True}

    static_root = settings.static_dir if settings.static_dir is not None else Path(__file__).resolve().parent.parent / "static"
    resolved_root = static_root.resolve()
    index_path = resolved_root / "index.html"

    def safe_path(path: Path) -> bool:
        try:
            path.resolve().relative_to(resolved_root)
        except (ValueError, OSError):
            return False
        return True

    if safe_path(index_path) and index_path.is_file():
        def serve_spa(request: Request) -> FileResponse:
            if not safe_path(index_path) or not index_path.is_file():
                raise HTTPException(status_code=404, detail="Not Found")
            full_path = request.path_params.get("full_path", "")
            if "\x00" in full_path:
                return FileResponse(index_path)
            current = resolved_root
            for segment in full_path.split("/"):
                if not segment or segment == ".":
                    continue
                if segment == "..":
                    return FileResponse(index_path)
                current = current / segment
                if current.is_symlink() and not safe_path(current):
                    return FileResponse(index_path)
            if safe_path(current) and current.is_file():
                return FileResponse(current.resolve())
            return FileResponse(index_path)

        class _SpaRoute(Route):
            def matches(self, scope):
                path = scope.get("path", "")
                if path in {"/api", "/ws"} or path.startswith(("/api/", "/ws/")):
                    return Match.NONE, {}
                return super().matches(scope)

        app.router.routes.append(_SpaRoute("/", endpoint=serve_spa, methods=["GET", "HEAD"]))
        app.router.routes.append(_SpaRoute("/{full_path:path}", endpoint=serve_spa, methods=["GET", "HEAD"]))
    return app
