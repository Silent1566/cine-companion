"""Authenticated REST API for cinema search, recommendations and ratings."""

from __future__ import annotations

from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from app.schemas.common import MediaRef, SourceRef

router = APIRouter(prefix="/api/v1")


class RecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona_id: str = Field(min_length=1)
    mood_prompt: str = Field(min_length=1)
    limit: int = Field(default=5, ge=1, le=5)


class MediaStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_key: str = Field(min_length=1)
    media_type: Literal["movie", "tv"]
    title: str = Field(min_length=1)
    original_title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None
    douban_id: str | None = None
    season: int | None = None
    episode: int | None = None
    episode_label: str | None = None
    episode_index: int | None = Field(default=None, ge=0)
    source_ref: SourceRef | None = None
    watch_status: Literal["none", "watchlist", "watching", "watched", "dropped"]
    external_ratings: dict | None = None
    poster_url: str | None = None
    genres: list[str] | None = None


class RatingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona_id: str = Field(min_length=1)
    media_ref: MediaRef
    user_score: FiniteFloat = Field(ge=0, le=10)
    user_note: str = ""
    season: int | None = None
    episode: int | None = None


def _ensure_persona(request: Request, persona_id: str) -> None:
    with closing(request.app.state.db.connect()) as conn:
        exists = conn.execute("SELECT 1 FROM personas WHERE id=?", (persona_id,)).fetchone()
    if exists is None:
        raise HTTPException(status_code=404, detail="Persona not found")


@router.get("/cine/search")
async def search_cinema(request: Request, q: str = Query(min_length=1),
                       media_type: Literal["movie", "tv"] | None = None) -> list[dict]:
    return await request.app.state.cine_catalog.search(q, media_type)


@router.post("/cine/recommend")
async def recommend(request: Request, payload: RecommendationRequest) -> list[dict]:
    try:
        return await request.app.state.cine_recommender.recommend(
            payload.persona_id, payload.mood_prompt, payload.limit)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Persona not found") from exc


@router.get("/cine/media")
def list_cinema_media(request: Request, watch_status: str | None = None,
                      limit: int = Query(default=100, ge=1, le=1000)) -> list[dict]:
    try:
        return request.app.state.cine_catalog.list_media(watch_status, limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/cine/media/{media_key:path}")
def get_cinema_media(media_key: str, request: Request) -> dict:
    item = request.app.state.cine_catalog.get_media(media_key)
    if item is None:
        raise HTTPException(status_code=404, detail="Media not found")
    return item


@router.put("/cine/media/{media_key:path}")
def update_cinema_media(media_key: str, payload: MediaStatusRequest, request: Request) -> dict:
    media_ref = MediaRef.model_validate(payload.model_dump(exclude={
        "watch_status", "external_ratings", "poster_url", "genres"}) | {"media_key": media_key})
    try:
        return request.app.state.cine_catalog.upsert_media_status(
            media_ref, payload.watch_status, payload.external_ratings, payload.poster_url, payload.genres)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/cine/ratings")
def list_cinema_ratings(request: Request, persona_id: str | None = None, media_key: str | None = None,
                        limit: int = Query(default=100, ge=1, le=1000)) -> list[dict]:
    return request.app.state.cine_recommender.list_ratings(persona_id, media_key, limit)


@router.post("/cine/ratings")
async def create_cinema_rating(payload: RatingRequest, request: Request) -> dict:
    _ensure_persona(request, payload.persona_id)
    try:
        return await request.app.state.cine_recommender.submit_rating(
            payload.persona_id, payload.media_ref, payload.user_score, payload.user_note,
            payload.season, payload.episode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
