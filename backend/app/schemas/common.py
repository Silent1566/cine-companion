from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    site_key: str
    vod_id: str


class MediaRef(BaseModel):
    media_key: str
    media_type: Literal["movie", "tv"]
    title: str
    original_title: str | None = None
    year: int | None = None
    tmdb_id: int | None = None
    imdb_id: str | None = None
    douban_id: str | None = None
    season: int | None = None
    episode: int | None = None
    episode_label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    episode_index: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    source_ref: SourceRef | None = None


class AvatarCommand(BaseModel):
    emotion: Literal[
        "neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy"
    ] = "neutral"
    intensity: float = Field(default=0.5, ge=0, le=1)
    gesture: str = "none"
    look_at: str = "user"
    speaking: bool = False


class WsEnvelope(BaseModel):
    type: str
    id: str
    ts: int | float
    payload: dict[str, Any]
