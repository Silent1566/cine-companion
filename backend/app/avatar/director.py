"""Parse leading avatar directives from assistant replies."""

from __future__ import annotations

import math
import re

from app.schemas.common import AvatarCommand

_TAG = re.compile(r"^\s*\[([^\]]*)\]")
_ALLOWED_EMOTIONS = {"neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy"}
_DIRECTIVE_KEYS = {"emotion", "gesture", "intensity", "look_at", "speaking"}
_MAX_OPEN_TAG_LEN = 160


def _parse_directives(body: str) -> AvatarCommand:
    values: dict[str, str] = {}
    for item in re.split(r"[|,]", body):
        sep = ":" if ":" in item else "=" if "=" in item else None
        if not sep:
            continue
        key, value = item.split(sep, 1)
        key = key.strip()
        if key in _DIRECTIVE_KEYS:
            values[key] = value.strip()
    try:
        raw_intensity = float(values.get("intensity", "0.5"))
        intensity = max(0.0, min(1.0, raw_intensity)) if math.isfinite(raw_intensity) else 0.5
    except ValueError:
        intensity = 0.5
    emotion = values.get("emotion", "neutral")
    return AvatarCommand(
        emotion=emotion if emotion in _ALLOWED_EMOTIONS else "neutral",
        intensity=intensity,
        gesture=values.get("gesture", "none") or "none",
        look_at=values.get("look_at", "user") or "user",
        speaking=values.get("speaking", "false").lower() in {"true", "1", "yes"},
    )


def extract_leading_tag(buffer: str) -> tuple[bool, AvatarCommand | None, str]:
    """Inspect leading bracket tag for streaming or full replies."""
    leading = buffer.lstrip()
    if not leading.startswith("["):
        return False, None, buffer
    match = _TAG.match(leading)
    if match is None:
        return (True, None, "") if len(leading) <= _MAX_OPEN_TAG_LEN else (False, None, buffer)
    body = match.group(1)
    keys = {
        part.split(sep, 1)[0].strip()
        for part in re.split(r"[|,]", body)
        for sep in (":", "=")
        if sep in part
    }
    if not keys.intersection(_DIRECTIVE_KEYS):
        return False, None, buffer
    offset = len(buffer) - len(leading) + match.end()
    return True, _parse_directives(body), buffer[offset:].lstrip()


class AvatarDirector:
    @staticmethod
    def parse_reply(raw_text: str) -> tuple[str, AvatarCommand]:
        found, command, clean = extract_leading_tag(raw_text)
        if found and command is not None:
            return clean, command
        if found:
            return raw_text, AvatarCommand()
        if "?" in raw_text or "？" in raw_text:
            emotion = "surprised"
        elif "哈哈" in raw_text:
            emotion = "amused"
        elif "!" in raw_text or "！" in raw_text:
            emotion = "happy"
        else:
            emotion = "neutral"
        return raw_text, AvatarCommand(emotion=emotion, intensity=0.35 if emotion != "neutral" else 0.5)
