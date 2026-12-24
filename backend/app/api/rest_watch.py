"""REST surface for spoiler-guarded watch sessions and co-watch rooms."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.common import MediaRef
from app.watch.models import ProactiveMode, WatchClientType
from app.watch.session import WatchNotFoundError

router = APIRouter(prefix="/api/v1/watch")


class WatchSessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persona_id: str = Field(min_length=1)
    persona_ids: list[str] = Field(default_factory=list)
    client_type: WatchClientType
    media_ref: MediaRef
    proactive_mode: ProactiveMode = "balanced"
    subtitles_text: str | None = None
    subtitles_format: Literal["srt", "ass", "ssa", "vtt"] | None = None



class WatchSessionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proactive_mode: ProactiveMode | None = None
    status: Literal["active", "paused"] | None = None
    persona_ids: list[str] | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> "WatchSessionPatch":
        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class WatchSessionEnd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["completed", "abandoned"] = "completed"
    user_rating: float | None = Field(default=None, ge=0, le=10, allow_inf_nan=False)
    notes: str = ""
    duration_watched_ms: int | None = Field(default=None, ge=0, le=2**63 - 2001)


def _service(request: Request):
    return request.app.state.watch_service


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=404, detail=detail)


@router.post("/sessions", status_code=201)
def create_watch_session(payload: WatchSessionCreate, request: Request) -> dict[str, Any]:
    try:
        return _service(request).create_session(
            payload.persona_id, payload.client_type, payload.media_ref.model_dump(),
            persona_ids=payload.persona_ids, proactive_mode=payload.proactive_mode,
            subtitles_text=payload.subtitles_text, subtitles_format=payload.subtitles_format,
        )
    except WatchNotFoundError as exc:
        raise _not_found(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/sessions")
def list_watch_sessions(
    request: Request, persona_id: str | None = Query(default=None, min_length=1),
    status: Literal["active", "paused", "completed", "abandoned"] | None = None,
    limit: int = Query(default=30, ge=1, le=500),
) -> dict[str, Any]:
    try:
        sessions = _service(request).list_sessions(persona_id=persona_id, status=status, limit=limit)
    except WatchNotFoundError as exc:
        raise _not_found(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"sessions": sessions}


@router.get("/sessions/{session_id}")
def get_watch_session(session_id: str, request: Request) -> dict[str, Any]:
    session = _service(request).get_session(session_id)
    if session is None:
        raise _not_found("Watch session not found")
    return session


@router.patch("/sessions/{session_id}")
def patch_watch_session(session_id: str, payload: WatchSessionPatch, request: Request) -> dict[str, Any]:
    try:
        return _service(request).update_session(
            session_id, proactive_mode=payload.proactive_mode, status=payload.status, persona_ids=payload.persona_ids,
        )
    except WatchNotFoundError as exc:
        raise _not_found(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/end")
async def end_watch_session(session_id: str, request: Request, payload: WatchSessionEnd | None = None) -> dict[str, Any]:
    options = payload or WatchSessionEnd()
    try:
        return await _service(request).end_session(
            session_id, status=options.status, user_rating=options.user_rating,
            notes=options.notes, duration_watched_ms=options.duration_watched_ms,
        )
    except WatchNotFoundError as exc:
        raise _not_found(str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/sessions/{session_id}/context")
def get_watch_context(
    session_id: str, request: Request, position_ms: int | None = Query(default=None, ge=0),
) -> dict[str, Any]:
    context = _service(request).build_watch_context(session_id, position_ms=position_ms)
    if context is None:
        raise _not_found("Watch session not found")
    return {
        "watch_session_id": context.watch_session_id, "media_title": context.media_title,
        "episode_label": context.episode_label, "position_ms": context.position_ms,
        "duration_ms": context.duration_ms, "is_playing": context.is_playing,
        "proactive_mode": context.proactive_mode,
        "recent_subtitles": [cue.model_dump() for cue in context.recent_subtitles],
        "recent_visual_notes": context.recent_visual_notes, "prompt_block": context.prompt_block,
    }
