"""Shared data contract for short, attributed film evidence (never a transcript)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True, frozen=True)

    @field_validator("*", mode="before")
    @classmethod
    def plain(cls, value):
        if isinstance(value, str) and re.search(r"[\x00-\x1f\x7f]|://|[A-Za-z]:[\\/]|data:image|image_base64", value, re.I):
            raise ValueError("只接受单行文本，不接受链接、路径或图片")
        return value


class Work(_Record):
    media_type: Literal["movie", "tv"]
    title: str = Field(min_length=1, max_length=150)
    year: int | None = Field(default=None, ge=1800, le=9999)
    tmdb_id: int | None = Field(default=None, gt=0, le=2**53-1)

    @model_validator(mode="after")
    def version(self) -> Self:
        if not (self.year or self.tmdb_id) or self.title == "当前影片":
            raise ValueError("需要作品名及年份或 TMDB 编号")
        return self


Episode = Annotated[int, Field(ge=1, le=100000)]
Position = Annotated[int, Field(ge=0, le=2**53-1)]


class FilmPoint(_Record):
    work: Work
    season: Episode
    episode: Episode
    position_ms: Position

    @classmethod
    def from_ref(cls, ref: dict, position_ms: int) -> Self | None:
        try:
            work = Work.model_validate({k: ref[k] for k in Work.model_fields if k in ref})
            season, episode = 1, 1
            if work.media_type == "tv":
                season = ref["season"] if ref.get("season") is not None else 1
                episode = ref.get("episode")
                if episode is None and type(ref.get("episode_index")) is int:
                    episode = ref["episode_index"] + 1
            return cls(work=work, season=season, episode=episode, position_ms=position_ms)
        except ValidationError:
            return None  # Ambiguous works can still use the current, ephemeral window.


Name = Annotated[str, Field(min_length=1, max_length=45, pattern=r"^[\p{L}\p{M}\p{N} ·•・’'.,，()（）/\-]+$")]


class CastMember(_Record):
    name: Name
    role: Name | None = None


class FilmDetails(_Record):
    """A small, ephemeral subset of an already-matched player detail page."""

    media_type: Literal["tv", "movie"]
    tmdb_id: int = Field(gt=0, le=2**53-1)
    year: int | None = Field(default=None, ge=1800, le=9999)
    cast: list[CastMember] = Field(default_factory=list, max_length=12)
    directors: list[Name] = Field(default_factory=list, max_length=4)
    writers: list[Name] = Field(default_factory=list, max_length=4)
    rating: float | None = Field(default=None, ge=0, le=10)  # Zero votes: no score, still valid credits.


class FilmEntry(_Record):
    topic: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=320)
    source: str = Field(min_length=1, max_length=96)
    work: Work | None = None
    season: Episode | None = None
    episode: Episode | None = None
    position_ms: Position | None = None

    @model_validator(mode="after")
    def scope(self) -> Self:
        timeline = (self.season, self.episode, self.position_ms)
        if self.work is None:
            if any(x is not None for x in timeline):
                raise ValueError("通识条目不可带剧情进度")
        elif any(x is None for x in timeline) or (self.work.media_type == "movie" and timeline[:2] != (1, 1)):
            raise ValueError("作品条目须标注季、集和最早可知时点，电影按第 1 季第 1 集填写")
        return self


class FilmNote(FilmEntry):
    id: str
    kind: Literal["pack", "extract", "clue", "edited"]


class FilmPack(_Record):
    entries: list[FilmEntry] = Field(min_length=1, max_length=300)


@dataclass(frozen=True, slots=True)
class Extract:
    topic: str
    text: str
    quote: str  # A short verbatim substring, independently checked against watched lines.
