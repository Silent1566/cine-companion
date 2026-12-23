import logging
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    rest_cine,
    rest_config,
    rest_memories,
    rest_personas,
    ws_session,
)
from app.auth import require_auth
from app.avatar.assets import AvatarAssetStore
from app.chat.orchestrator import ChatOrchestrator
from app.cine.adapters import CineCatalogService, DoubanAdapter, TmdbAdapter
from app.cine.recommender import CineRecommender
from app.config import Settings
from app.db.database import Database
from app.llm.openai_client import OpenAICompatClient
from app.llm.router import SLOTS, LLMClient, ModelRouter
from app.memory.consolidator import MemoryConsolidator
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.voice.base import STTProvider, TTSProvider
from app.voice.providers import VoiceService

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
    app = FastAPI(title="CineCompanion", version="0.1.0")
    app.state.settings = settings
    app.state.db = db
    model_router = ModelRouter(db, settings)
    app.state.model_router = model_router
    voice_service = VoiceService(
        model_router, tts_override=tts_override, stt_override=stt_override,
    )
    app.state.voice_service = voice_service
    app.state.avatar_store = AvatarAssetStore(db, settings.data_dir / "assets" / "avatars")
    llm_client = llm_override or OpenAICompatClient(model_router)
    app.state.llm_client = llm_client
    cine_catalog = CineCatalogService(db, TmdbAdapter(model_router), DoubanAdapter(model_router))
    app.state.cine_catalog = cine_catalog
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
    app.state.chat_orchestrator = ChatOrchestrator(
        db, memory_store, bond_engine, consolidator, llm_client, voice_service,
    )
    app.include_router(rest_config.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_config.files_router)
    app.include_router(rest_cine.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_personas.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_memories.router, dependencies=[Depends(require_auth)])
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
                **{f"{slot}_configured": model_router.is_configured(slot) for slot in SLOTS},
            },
        }

    @app.get("/api/v1/auth/check", dependencies=[Depends(require_auth)])
    def auth_check() -> dict[str, bool]:
        return {"ok": True}

    static_root = settings.static_dir if settings.static_dir is not None else Path(__file__).resolve().parent.parent / "static"
    if (static_root / "index.html").is_file():
        resolved_root = static_root.resolve()

        @app.get("/")
        @app.get("/{full_path:path}")
        def serve_spa(full_path: str = "") -> FileResponse:
            if full_path == "api" or full_path.startswith("api/") or full_path == "ws" or full_path.startswith("ws/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if "\x00" in full_path:
                return FileResponse(resolved_root / "index.html")
            candidate = (resolved_root / full_path).resolve()
            try:
                candidate.relative_to(resolved_root)
            except ValueError:
                return FileResponse(resolved_root / "index.html")
            if candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(resolved_root / "index.html")

    return app
