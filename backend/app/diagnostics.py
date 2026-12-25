"""Bounded, in-memory diagnostics. Never retain a raw websocket envelope or exception."""

from collections import deque
from datetime import datetime, timezone


_STATES = {
    "chat.status": ("thinking", "tooling", "streaming"),
    "chat.done": ("done", "interrupted"),
    "tool.call": ("running", "done", "error", "timeout", "cancelled"),
    "watch.vision": ("ready", "duplicate", "unavailable", "timeout", "failed", "empty"),
    "error": ("chat_failed", "watch_failed", "watch_unavailable", "invalid_watch_payload", "tts_error", "other"),
    "model.install": ("downloading", "extracting", "ready", "failed", "cancelled"),
    "ollama.detect": ("online", "offline", "not_detected"),
}


class DiagnosticLog:
    """One log per application. Only enum values, numbers and fixed categories leave the process."""

    def __init__(self) -> None:
        self._events: deque[dict] = deque(maxlen=100)

    def record(self, event: str, status: str, duration_ms: int | None = None, *, kind: str = "") -> None:
        if status not in _STATES.get(event, ()):
            return
        entry = {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "event": event, "status": status}
        if type(duration_ms) is int and duration_ms >= 0:
            entry["duration_ms"] = duration_ms
        if kind in ("llm", "tts", "stt", "media", "web", "other"):
            entry["kind"] = kind
        self._events.append(entry)

    def websocket(self, event: str, payload: dict) -> None:
        if event == "chat.status":
            self.record(event, payload.get("stage"))
        elif event == "chat.done":
            self.record(event, "interrupted" if payload.get("interrupted") else "done")
        elif event == "error":
            code = payload.get("code")
            self.record(event, code if code in _STATES[event] else "other")
        elif event == "tool.call":
            name = payload.get("tool_name")
            kind = "media" if name == "search_media" else "web" if name == "web_search" else "other"
            self.record(event, payload.get("outcome", payload.get("status")), payload.get("duration_ms"), kind=kind)
        elif event == "watch.vision":
            self.record(event, payload.get("status"), payload.get("duration_ms"))

    def snapshot(self) -> list[dict]:
        return [entry.copy() for entry in self._events]
