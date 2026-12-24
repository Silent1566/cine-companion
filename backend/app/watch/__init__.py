"""Spoiler-locked watching, proactive room reactions, and per-persona watch settlement."""

from .models import (
    ProactiveReaction, SubtitleCue, WatchContextSnapshot, WatchKeyframeUpdate,
    WatchProactiveModeUpdate, WatchServiceProtocol, WatchStateUpdate, WatchSubtitleWindowUpdate,
)
from .proactive import ProactiveScheduler
from .session import WatchNotFoundError, WatchSessionService
from .spoiler_guard import build_spoiler_prompt, format_position, parse_ass, parse_srt, parse_subtitles, parse_vtt, slice_subtitles_for_position

__all__ = [
    "ProactiveReaction", "ProactiveScheduler", "SubtitleCue", "WatchContextSnapshot",
    "WatchKeyframeUpdate", "WatchNotFoundError", "WatchProactiveModeUpdate", "WatchServiceProtocol",
    "WatchSessionService", "WatchStateUpdate", "WatchSubtitleWindowUpdate",
    "build_spoiler_prompt", "format_position", "parse_ass", "parse_srt", "parse_subtitles", "parse_vtt",
    "slice_subtitles_for_position",
]
