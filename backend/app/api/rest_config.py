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
from app.llm.capabilities import ASSOCIATION_KEY, CAPABILITY_CATALOG, ModelAssociation
from app.llm.openai_client import (
    GatewayTestError,
    OpenAICompatClient,
    normalize_openai_base_url,
)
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
    association: ModelAssociation | None = None

    def apply(self, current: SlotConfig | None, *, require_chat_target: bool = False) -> SlotConfig:
        provider = self.provider.strip() if self.provider is not None else None
        if self.provider is not None and not provider:
            raise HTTPException(status_code=422, detail="模型服务商（provider）不能为空。")
        if current is None:
            if not provider:
                detail = "请填写模型服务商（例如 openai）。" if require_chat_target else "provider is required for a new slot"
                raise HTTPException(status_code=422, detail=detail)
            current = SlotConfig(self.slot, provider)
        if ASSOCIATION_KEY in (self.options or {}):
            raise HTTPException(status_code=422, detail="请使用独立的能力关联字段。")
        if self.association is not None and self.slot != "chat":
            raise HTTPException(status_code=422, detail="只有对话模型可以关联其他能力。")
        values = self.model_dump(exclude_none=True, exclude={"slot", "api_key", "association"})
        if provider is not None:
            values["provider"] = provider
        if self.slot == "chat":
            if self.model is not None:
                model = self.model.strip()
                if require_chat_target and not model:
                    raise HTTPException(status_code=422, detail="请填写模型名称。")
                values["model"] = model
            elif require_chat_target:
                raise HTTPException(status_code=422, detail="请填写模型名称。")
            if self.base_url is not None:
                try:
                    normalized_target = normalize_openai_base_url(self.base_url)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from None
                if self.api_key is None and current.api_key:
                    try:
                        saved_target = normalize_openai_base_url(current.base_url) if current.base_url else None
                    except ValueError:
                        saved_target = None
                    if saved_target != normalized_target:
                        raise HTTPException(
                            status_code=422,
                            detail="模型网关地址已更换，不会自动沿用已保存的密钥；请重新输入新地址的 API Key，或显式传入空字符串表示无需密钥。",
                        )
                values["base_url"] = normalized_target
            elif require_chat_target:
                raise HTTPException(status_code=422, detail="请填写模型网关地址。")
        if self.api_key is not None:
            raw_key = self.api_key.get_secret_value()
            if self.slot == "chat":
                if not raw_key.isascii() or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_key):
                    raise HTTPException(status_code=422, detail="模型密钥（API Key）格式不正确，不能包含换行或非 ASCII 字符。")
                raw_key = raw_key.strip()
            values["api_key"] = raw_key
        updated = replace(current, **values)
        if self.association is not None:
            try:
                if self.association.slots:
                    updated = replace(updated, base_url=normalize_openai_base_url(updated.base_url))
                self.association.check(updated.target)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            return replace(updated, association=self.association)
        if current.association is not None and current.target != updated.target:
            return replace(updated, association=ModelAssociation(slots=()))
        return updated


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
def list_providers(request: Request, include_catalog: bool = False) -> dict:
    result = {"slots": request.app.state.model_router.list_redacted()}
    if include_catalog:
        result["capability_catalog"] = CAPABILITY_CATALOG
    return result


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


@router.post("/config/providers/chat/test")
async def test_chat_provider(request: Request) -> dict:
    try:
        update = SlotUpdate.model_validate(await request.json())
    except ValueError:
        # Redact raw JSON/validation failures so candidate api_key is never echoed.
        raise HTTPException(status_code=422, detail="对话模型测试配置格式不正确。") from None
    if update.slot != "chat":
        raise HTTPException(status_code=422, detail="仅支持测试对话模型（chat）槽位。")
    current = await run_in_threadpool(request.app.state.model_router.get_configured_slot, "chat")
    candidate = update.apply(current, require_chat_target=True)
    llm_client = request.app.state.llm_client
    tester = llm_client if isinstance(llm_client, OpenAICompatClient) else OpenAICompatClient(request.app.state.model_router)
    try:
        model = await tester.test_chat_connection(candidate)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except GatewayTestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    return {"ok": True, "model": model}


@router.post("/voice/tts", response_model=None)
async def synthesize_voice(payload: TTSRequest, request: Request, raw: bool = False) -> Response | dict:
    try:
        if raw:
            audio_bytes, fmt = await request.app.state.voice_service.synthesize(payload.text, payload.voice)
            media_type = _AUDIO_MEDIA_TYPES.get(fmt.lower(), "application/octet-stream")
            return Response(content=audio_bytes, media_type=media_type)
        chunks: list[dict] = []
        fmt = "mp3"
        async for seq, sentence, audio_bytes, chunk_fmt in (
            request.app.state.voice_service.synthesize_sentences(payload.text, payload.voice)
        ):
            fmt = chunk_fmt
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
    return {
        "format": fmt,
        "audio_base64": chunks[0]["audio_base64"] if len(chunks) == 1 else None,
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
