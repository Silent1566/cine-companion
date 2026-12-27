"""Shared contracts for M2 spoiler-guarded watching and M3 multi-persona co-watch rooms."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from app.cine.film_types import FilmPoint
    from .vision import TextBackup

WatchClientType = Literal["web_local", "web_capture", "webhtv_pc", "webhtv_android"]
WatchStatus = Literal["active", "paused", "completed", "abandoned"]
ProactiveMode = Literal["quiet", "balanced", "chatty"]
KeyframeReason = Literal["change", "user_ask"]
ControlAction = Literal["pause", "seek_relative"]


class SubtitleCue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str = Field(min_length=1)


class ViewerComment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    at_ms: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=512)


class MatchedDanmaku(BaseModel):
    """Present only on a consented playback snapshot, never stored in media_ref."""

    model_config = ConfigDict(extra="forbid")

    media_key: str = Field(min_length=1, max_length=128)
    items: list[ViewerComment] = Field(max_length=30)


class WatchStateUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    watch_session_id: str = Field(min_length=1)
    media_ref: dict[str, Any] | None = None
    matched_danmaku: MatchedDanmaku | None = None
    # Missing policy identifies legacy clients; they remain progress-locked.
    spoiler_guard: bool | None = None
    typing: bool = False
    user_turn: bool = False
    position_ms: int = Field(ge=0)
    duration_ms: int = Field(default=0, ge=0)
    is_playing: bool = True
    timeline_revision: int = Field(default=0, ge=0)


class WatchSubtitleWindowUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    watch_session_id: str = Field(min_length=1)
    position_ms: int = Field(ge=0)
    cues: list[SubtitleCue] = Field(default_factory=list)
    timeline_revision: int = Field(default=0, ge=0)


class WatchKeyframeUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    watch_session_id: str = Field(min_length=1)
    position_ms: int = Field(ge=0)
    image_base64: str = Field(min_length=1)
    frame_hash: str = ""
    diff_score: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: KeyframeReason = "change"
    read_screen_text: bool = False  # Explicit PC question, not an automatic scene change.
    timeline_revision: int = Field(default=0, ge=0)


class WatchProactiveModeUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    watch_session_id: str = Field(min_length=1)
    mode: ProactiveMode


@dataclass(frozen=True, slots=True)
class ProactiveReaction:
    """Single proactive companion output emitted during watch playback."""

    persona_id: str
    persona_name: str
    text: str
    emotion: str = "amused"
    playback_ms: int = 0
    style: str = "scroll"
    control_suggestion: dict[str, Any] | None = None


@dataclass(slots=True)
class WatchContextSnapshot:
    """Spoiler-locked watch context safe to inject into LLM prompts."""

    watch_session_id: str
    media_title: str
    episode_label: str | None
    position_ms: int
    duration_ms: int
    is_playing: bool
    proactive_mode: ProactiveMode
    recent_subtitles: list[SubtitleCue] = field(default_factory=list)
    recent_visual_notes: list[str] = field(default_factory=list)
    prompt_block: str = ""
    matched_danmaku: list[ViewerComment] = field(default_factory=list)
    hard_subtitles: list[SubtitleCue] = field(default_factory=list)
    film_point: FilmPoint | None = None
    solo_pc: bool = False


class WatchServiceProtocol(Protocol):
    """Minimal contract consumed by ChatOrchestrator and WebSocket handlers."""

    def get_session(self, session_id: str) -> dict[str, Any] | None: ...
    def list_participants(self, session_id: str) -> list[dict[str, Any]]: ...
    def update_state(self, update: WatchStateUpdate) -> dict[str, Any]: ...
    def bind_pc_turn(self, session_id: str, cancel: asyncio.Event) -> Callable[[], None]: ...
    def invalidate_pc_snapshot(self, session_id: str) -> None: ...
    def ingest_subtitle_window(self, update: WatchSubtitleWindowUpdate) -> dict[str, Any]: ...
    async def ingest_keyframe(self, update: WatchKeyframeUpdate, *, backup: TextBackup | None = None) -> dict[str, Any]: ...
    def set_proactive_mode(self, session_id: str, mode: ProactiveMode) -> dict[str, Any]: ...
    def build_watch_context(self, session_id: str, *, position_ms: int | None = None) -> WatchContextSnapshot | None: ...
    async def maybe_generate_proactive(
        self,
        session_id: str,
        *,
        persona_id: str | None = None,
        reason: str = "state",
        diff_score: float = 0.0,
    ) -> list[ProactiveReaction]: ...
