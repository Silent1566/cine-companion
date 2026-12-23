"""Authenticated memory, diary, and taste-trait endpoints."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from app.memory.store import MemoryKind

router = APIRouter(prefix="/api/v1")


class MemoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: MemoryKind
    summary: str = Field(min_length=1)
    detail: str = ""
    media_ref_key: str | None = None
    importance: int = Field(default=3, ge=1, le=5)
    embedding: list[FiniteFloat] | None = None
    source_session_id: str | None = None


class MemoryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: MemoryKind | None = None
    summary: str | None = Field(default=None, min_length=1)
    detail: str | None = None
    media_ref_key: str | None = None
    importance: int | None = Field(default=None, ge=1, le=5)
    embedding: list[FiniteFloat] | None = None
    source_session_id: str | None = None


class DiaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watch_session_id: str | None = None
    media_ref: Any = None
    title: str = ""
    episode_label: str | None = None
    watched_date: str | None = None
    summary: str = ""
    highlights: Any = None
    user_rating: float | None = Field(default=None, ge=0, le=10)
    companion_rating: float | None = Field(default=None, ge=0, le=10)
    companion_review: str | None = None
    snapshot_path: str | None = None


class DiaryPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    watch_session_id: str | None = None
    media_ref: Any = None
    title: str | None = None
    episode_label: str | None = None
    watched_date: str | None = None
    summary: str | None = None
    highlights: Any = None
    user_rating: float | None = Field(default=None, ge=0, le=10)
    companion_rating: float | None = Field(default=None, ge=0, le=10)
    companion_review: str | None = None
    snapshot_path: str | None = None


def _ensure_persona(request: Request, persona_id: str) -> None:
    with closing(request.app.state.db.connect()) as conn:
        if conn.execute("SELECT 1 FROM personas WHERE id = ?", (persona_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Persona not found")


@router.get("/personas/{persona_id}/memories")
def list_memories(
    persona_id: str, request: Request, query: str | None = None, kind: str | None = None,
    include_superseded: bool = False, limit: int = Query(50, ge=1, le=500),
) -> list[dict[str, Any]]:
    _ensure_persona(request, persona_id)
    return request.app.state.memory_store.list_memories(persona_id, query, kind, include_superseded, limit)


@router.post("/personas/{persona_id}/memories")
def create_memory(persona_id: str, payload: MemoryCreate, request: Request) -> dict[str, Any]:
    _ensure_persona(request, persona_id)
    return request.app.state.memory_store.add_memory(persona_id, **payload.model_dump())


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: str, payload: MemoryPatch, request: Request) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    if any(changes[key] is None for key in changes.keys() & {"kind", "summary", "detail", "importance"}):
        raise HTTPException(status_code=422, detail="Memory fields cannot be null")
    result = request.app.state.memory_store.update_memory(memory_id, **changes)
    if result is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return result


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: str, request: Request) -> dict[str, bool]:
    if not request.app.state.memory_store.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": True}


@router.get("/personas/{persona_id}/diaries")
def list_diaries(persona_id: str, request: Request, limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
    _ensure_persona(request, persona_id)
    return request.app.state.memory_store.list_diaries(persona_id, limit)


@router.post("/personas/{persona_id}/diaries")
def create_diary(persona_id: str, payload: DiaryCreate, request: Request) -> dict[str, Any]:
    _ensure_persona(request, persona_id)
    try:
        return request.app.state.memory_store.create_diary(persona_id, **payload.model_dump())
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=422, detail="Invalid watch session") from exc


@router.patch("/personas/{persona_id}/diaries")
@router.patch("/personas/{persona_id}/diaries/{diary_id}")
@router.patch("/diaries/{diary_id}")
def update_diary(
    diary_id: str, payload: DiaryPatch, request: Request, persona_id: str | None = None,
) -> dict[str, Any]:
    """On the collection path, pass the diary_id query parameter."""
    changes = payload.model_dump(exclude_unset=True)
    if any(changes[key] is None for key in changes.keys() & {"title", "watched_date", "summary"}):
        raise HTTPException(status_code=422, detail="Diary fields cannot be null")
    try:
        result = request.app.state.memory_store.update_diary(diary_id, persona_id=persona_id, **changes)
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(status_code=422, detail="Invalid watch session") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Diary not found")
    return result


@router.delete("/personas/{persona_id}/diaries")
@router.delete("/personas/{persona_id}/diaries/{diary_id}")
@router.delete("/diaries/{diary_id}")
def delete_diary(diary_id: str, request: Request, persona_id: str | None = None) -> dict[str, bool]:
    if not request.app.state.memory_store.delete_diary(diary_id, persona_id=persona_id):
        raise HTTPException(status_code=404, detail="Diary not found")
    return {"deleted": True}


@router.delete("/taste-traits/{trait_id}")
def delete_taste_trait(trait_id: str, request: Request) -> dict[str, bool]:
    if not request.app.state.memory_store.delete_taste_trait(trait_id):
        raise HTTPException(status_code=404, detail="Taste trait not found")
    return {"deleted": True}
