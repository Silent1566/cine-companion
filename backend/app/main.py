import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import rest_cine, rest_config, rest_memories, rest_personas
from app.memory.consolidator import MemoryConsolidator
from app.memory.growth import BondEngine
from app.memory.store import MemoryStore
from app.auth import require_auth
from app.cine.adapters import CineCatalogService, DoubanAdapter, TmdbAdapter
from app.cine.recommender import CineRecommender
from app.config import Settings
from app.db.database import Database
from app.llm.openai_client import OpenAICompatClient
from app.llm.router import SLOTS, ModelRouter
from app.voice.providers import VoiceService
from app.avatar.assets import AvatarAssetStore

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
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
    app.state.voice_service = VoiceService(model_router)
    app.state.avatar_store = AvatarAssetStore(db, settings.data_dir / "assets" / "avatars")
    app.state.llm_client = OpenAICompatClient(model_router)
    cine_catalog = CineCatalogService(db, TmdbAdapter(model_router), DoubanAdapter(model_router))
    app.state.cine_catalog = cine_catalog
    memory_store = MemoryStore(db)
    bond_engine = BondEngine(db)
    app.state.memory_store = memory_store
    app.state.cine_recommender = CineRecommender(db, memory_store, cine_catalog, app.state.llm_client)
    app.state.bond_engine = bond_engine
    app.state.consolidator = MemoryConsolidator(db, memory_store, bond_engine, app.state.llm_client)
    app.include_router(rest_config.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_config.files_router)
    app.include_router(rest_cine.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_personas.router, dependencies=[Depends(require_auth)])
    app.include_router(rest_memories.router, dependencies=[Depends(require_auth)])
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

    return app
