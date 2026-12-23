"""Authenticated model slot configuration, voice synthesis/transcription, and avatar assets."""

from __future__ import annotations

import base64
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter
from starlette.concurrency import run_in_threadpool

from app.auth import verify_ws_token
from app.llm.router import ModelRouter, SlotConfig

router = APIRouter(prefix="/api/v1")
files_router = APIRouter()
Slot = Literal["chat", "vision", "memory", "embedding", "tts", "stt", "tmdb", "douban"]
_AUDIO_MEDIA_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "flac": "audio/flac"}


class SlotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot: Slot
    provider: str | None = Field(default=None, min_length=1)
    base_url: str | None = None
    model: str | None = None
    api_key: SecretStr | None = None
    options: dict | None = None

    def apply(self, current: SlotConfig | None) -> SlotConfig:
        if current is None:
            if not self.provider:
                raise HTTPException(status_code=422, detail="provider is required for a new slot")
            current = SlotConfig(self.slot, self.provider)
        values = self.model_dump(exclude_none=True, exclude={"slot", "api_key"})
        if self.api_key is not None:
            values["api_key"] = self.api_key.get_secret_value()
        return replace(current, **values)


class SlotUpdates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slots: list[SlotUpdate] = Field(min_length=1)


class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1)
    voice: str = "zh-CN-XiaoxiaoNeural"


class AvatarUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1)
    expression_map: dict[str, str] | None = None


updates_adapter = TypeAdapter(SlotUpdate | SlotUpdates)


@router.get("/config/providers")
def list_providers(request: Request) -> dict:
    return {"slots": request.app.state.model_router.list_redacted()}


def _save_slots(model_router: ModelRouter, updates: list[SlotUpdate]) -> dict:
    if len({update.slot for update in updates}) != len(updates):
        raise HTTPException(status_code=422, detail="Each provider slot may appear only once")
    # Validate every update before writing; never inherit another slot’s credentials.
    configs = [update.apply(model_router.get_configured_slot(update.slot)) for update in updates]
    for config in configs:
        model_router.upsert_slot(config)
    return {"slots": model_router.list_redacted()}


@router.put("/config/providers")
async def put_providers(request: Request) -> dict:
    try:
        parsed = updates_adapter.validate_python(await request.json())
    except ValueError:
        # Framework validation errors can echo the raw input (including api_key).
        raise HTTPException(status_code=422, detail="Invalid provider configuration") from None
    updates = parsed.slots if isinstance(parsed, SlotUpdates) else [parsed]
    return await run_in_threadpool(_save_slots, request.app.state.model_router, updates)


@router.post("/voice/tts", response_model=None)
async def synthesize_voice(payload: TTSRequest, request: Request, raw: bool = False) -> Response | dict:
    try:
        if raw:
            audio_bytes, fmt = await request.app.state.voice_service.synthesize(payload.text, payload.voice)
            media_type = _AUDIO_MEDIA_TYPES.get(fmt.lower(), "application/octet-stream")
            return Response(content=audio_bytes, media_type=media_type)
        chunks: list[dict] = []
        raw_parts: list[bytes] = []
        fmt = "mp3"
        async for seq, sentence, audio_bytes, chunk_fmt in (
            request.app.state.voice_service.synthesize_sentences(payload.text, payload.voice)
        ):
            fmt = chunk_fmt
            raw_parts.append(audio_bytes)
            chunks.append({
                "seq": seq,
                "text": sentence,
                "format": chunk_fmt,
                "audio_base64": base64.b64encode(audio_bytes).decode("ascii"),
            })
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    combined = b"".join(raw_parts)
    return {
        "format": fmt,
        "audio_base64": base64.b64encode(combined).decode("ascii"),
        "voice": payload.voice,
        "chunks": chunks,
    }


@router.post("/voice/transcribe")
async def transcribe_voice(request: Request, file: UploadFile = File(...)) -> dict:
    audio_bytes = await file.read()
    try:
        text = await request.app.state.voice_service.transcribe(
            audio_bytes,
            filename=file.filename or "audio.webm",
            content_type=file.content_type or "audio/webm",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"text": text}


@router.get("/avatars")
def list_avatars(request: Request) -> dict:
    return {"avatars": request.app.state.avatar_store.list_assets()}


@router.post("/avatars", status_code=201)
async def import_avatar(
    request: Request,
    file: UploadFile = File(...),
    name: str = Form(...),
    format: str | None = Form(None),
) -> dict:
    data = await file.read()
    kind = (format or file.filename or "").lower()
    try:
        if kind == "vrm" or kind.endswith(".vrm"):
            return await run_in_threadpool(
                request.app.state.avatar_store.import_vrm,
                name,
                data,
                file.filename or "model.vrm",
            )
        if kind in {"live2d", "zip"} or kind.endswith(".zip"):
            return await run_in_threadpool(
                request.app.state.avatar_store.import_live2d_zip,
                name,
                data,
            )
        raise ValueError("unsupported avatar format; expected .vrm or Live2D .zip")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/avatars/{asset_id}")
def patch_avatar(asset_id: str, payload: AvatarUpdate, request: Request) -> dict:
    if payload.name is None and payload.expression_map is None:
        raise HTTPException(status_code=422, detail="Nothing to update")
    updated = request.app.state.avatar_store.update_asset(
        asset_id,
        name=payload.name,
        expression_map=payload.expression_map,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    return updated


@router.delete("/avatars/{asset_id}")
def delete_avatar(asset_id: str, request: Request) -> dict:
    try:
        deleted = request.app.state.avatar_store.delete_asset(asset_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Avatar not found")
    return {"ok": True}


@files_router.get("/api/v1/avatars/{asset_id}/files/{file_path:path}")
def get_avatar_file(
    asset_id: str,
    file_path: str,
    request: Request,
    token: str | None = None,
) -> FileResponse:
    auth = request.headers.get("Authorization") or token
    if not verify_ws_token(auth, request.app.state.settings):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        resolved = request.app.state.avatar_store.resolve_asset_file(asset_id, file_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Avatar file not found") from None
    return FileResponse(resolved)
