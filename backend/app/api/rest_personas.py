"""Authenticated persona and relationship endpoints."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/api/v1")


class PersonaCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    tagline: str = ""
    system_persona: str = ""
    speaking_style: str = ""
    watch_chattiness: Literal["quiet", "balanced", "chatty"] = "balanced"
    user_nickname: str = ""
    avatar_asset_id: str = "builtin-default-3d"
    tts_voice: str = "zh-CN-XiaoxiaoNeural"


class PersonaPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    tagline: str | None = None
    system_persona: str | None = None
    speaking_style: str | None = None
    watch_chattiness: Literal["quiet", "balanced", "chatty"] | None = None
    user_nickname: str | None = None
    avatar_asset_id: str | None = None
    tts_voice: str | None = None


def _persona(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def _get_persona(request: Request, persona_id: str) -> dict[str, Any]:
    with closing(request.app.state.db.connect()) as conn:
        row = conn.execute("SELECT * FROM personas WHERE id = ?", (persona_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Persona not found")
    return _persona(row)


@router.get("/personas")
def list_personas(request: Request) -> list[dict[str, Any]]:
    with closing(request.app.state.db.connect()) as conn:
        rows = conn.execute("SELECT * FROM personas ORDER BY created_at ASC, id ASC").fetchall()
    return [_persona(row) for row in rows]


@router.post("/personas")
def create_persona(payload: PersonaCreate, request: Request) -> dict[str, Any]:
    persona_id = str(uuid.uuid4())
    values = payload.model_dump()
    with closing(request.app.state.db.connect()) as conn, conn:
        try:
            conn.execute(
                """INSERT INTO personas(
                id, name, tagline, system_persona, speaking_style, watch_chattiness, user_nickname, avatar_asset_id, tts_voice
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (persona_id, values["name"], values["tagline"], values["system_persona"], values["speaking_style"],
                 values["watch_chattiness"], values["user_nickname"], values["avatar_asset_id"], values["tts_voice"]),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=400, detail="Invalid persona or avatar asset") from exc
        row = conn.execute("SELECT * FROM personas WHERE id = ?", (persona_id,)).fetchone()
    return _persona(row)


@router.get("/personas/{persona_id}")
def get_persona(persona_id: str, request: Request) -> dict[str, Any]:
    return _get_persona(request, persona_id)


@router.patch("/personas/{persona_id}")
def update_persona(persona_id: str, payload: PersonaPatch, request: Request) -> dict[str, Any]:
    _get_persona(request, persona_id)
    values = payload.model_dump(exclude_unset=True)
    if not values:
        return _get_persona(request, persona_id)
    assignments = ", ".join(f"{key} = ?" for key in values)
    if None in values.values():
        raise HTTPException(status_code=422, detail="Persona fields cannot be null")
    params = [*values.values(), persona_id]
    with closing(request.app.state.db.connect()) as conn, conn:
        try:
            conn.execute(f"UPDATE personas SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", params)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=400, detail="Invalid persona or avatar asset") from exc
    return _get_persona(request, persona_id)


@router.delete("/personas/{persona_id}")
def delete_persona(persona_id: str, request: Request) -> dict[str, bool]:
    with closing(request.app.state.db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM personas WHERE id = ?", (persona_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Persona not found")
        count = conn.execute("SELECT COUNT(*) FROM personas").fetchone()[0]
        if count <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last persona")
        conn.execute("DELETE FROM memories_fts WHERE persona_id = ?", (persona_id,))
        conn.execute("DELETE FROM personas WHERE id = ?", (persona_id,))
    return {"deleted": True}


@router.get("/personas/{persona_id}/bond")
def get_bond(persona_id: str, request: Request) -> dict[str, Any]:
    _get_persona(request, persona_id)
    state = request.app.state.bond_engine.evaluate(persona_id)
    state["taste_traits"] = request.app.state.memory_store.list_taste_traits(persona_id)
    return state
