"""Low-noise, spoiler-locked proactive reactions with round-robin room speakers."""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.llm.router import LLMClient

from .models import ProactiveReaction, SubtitleCue, WatchContextSnapshot
from .spoiler_guard import VIEWER_RULE, echoes_viewer, viewer_material

_DRAMATIC = re.compile("救命|小心|危险|不可能|真相|凶手|背叛|爆炸|快跑|天啊|[!！]")
_NOISE = {"嗯", "嗯嗯", "啊", "啊啊", "哦", "哦哦", "音乐", "背景音乐", "掌声", "笑声", "叹气", "music"}


def slot_available(client: LLMClient | None, slot: str) -> bool:
    """Use effective router availability, including documented chat fallback."""
    if client is None:
        return False
    try:
        router = getattr(client, "router", None)
        if router is not None and hasattr(router, "is_configured"):
            return bool(router.is_configured(slot))
        configured = getattr(client, "configured_slots", None)
        if configured is not None:
            return slot in configured
        if hasattr(client, "is_configured"):
            return bool(client.is_configured(slot))
        return True
    except Exception:
        return False


def _cue_key(cue: SubtitleCue) -> tuple[int, int, str]:
    return cue.start_ms, cue.end_ms, cue.text


def _meaningful(cue: SubtitleCue) -> bool:
    text = re.sub("[\\W_]+", "", cue.text).lower()
    return len(text) >= 2 and text not in _NOISE


@dataclass(slots=True)
class _ScheduleState:
    last_emitted: float | None = None
    seen_cues: set[tuple[int, int, str]] = field(default_factory=set)
    next_speaker: int = 0


class ProactiveScheduler:
    def __init__(
        self, llm_client: LLMClient | None = None, *, balanced_cooldown_s: float = 45.0,
        chatty_cooldown_s: float = 18.0, clock: Callable[[], float] = time.monotonic,
        balanced_cooldown: float | None = None, chatty_cooldown: float | None = None,
    ) -> None:
        if balanced_cooldown is not None:
            balanced_cooldown_s = balanced_cooldown
        if chatty_cooldown is not None:
            chatty_cooldown_s = chatty_cooldown
        if any(not math.isfinite(value) or value < 0 for value in (balanced_cooldown_s, chatty_cooldown_s)):
            raise ValueError("Proactive cooldowns must be finite and non-negative")
        self.llm_client = llm_client
        self.balanced_cooldown_s = balanced_cooldown_s
        self.chatty_cooldown_s = chatty_cooldown_s
        self.clock = clock
        self._states: dict[str, _ScheduleState] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @property
    def balanced_cooldown(self) -> float:
        return self.balanced_cooldown_s

    @balanced_cooldown.setter
    def balanced_cooldown(self, value: float) -> None:
        if not math.isfinite(value) or value < 0:
            raise ValueError("Proactive cooldowns must be finite and non-negative")
        self.balanced_cooldown_s = value

    @property
    def chatty_cooldown(self) -> float:
        return self.chatty_cooldown_s

    @chatty_cooldown.setter
    def chatty_cooldown(self, value: float) -> None:
        if not math.isfinite(value) or value < 0:
            raise ValueError("Proactive cooldowns must be finite and non-negative")
        self.chatty_cooldown_s = value

    async def maybe_generate(
        self, context: WatchContextSnapshot, participants: list[dict[str, Any]], *,
        persona_id: str | None = None, reason: str = "state", diff_score: float = 0.0,
    ) -> list[ProactiveReaction]:
        if context.proactive_mode == "quiet" or not participants:
            return []
        if not math.isfinite(diff_score) or not 0 <= diff_score <= 1:
            raise ValueError("Invalid frame difference score")
        sid = context.watch_session_id
        lock = self._locks.setdefault(sid, asyncio.Lock())
        async with lock:
            state = self._states.setdefault(sid, _ScheduleState())
            now = self.clock()
            chatty = context.proactive_mode == "chatty"
            cooldown = self.chatty_cooldown_s if chatty else self.balanced_cooldown_s
            if state.last_emitted is not None and now - state.last_emitted < cooldown:
                return []
            new_cues = [cue for cue in context.recent_subtitles if _cue_key(cue) not in state.seen_cues]
            if not chatty:
                new_cues = [cue for cue in new_cues if _meaningful(cue)]
            threshold = 0.14 if chatty else 0.25
            if not new_cues and diff_score < threshold:
                return []
            ordered = sorted(participants, key=lambda item: item.get("role_order", 0))
            if persona_id is not None:
                candidates = [item for item in ordered if item["persona_id"] == persona_id]
                if not candidates:
                    return []
                speaker = candidates[0]
                speaker_index = ordered.index(speaker)
            else:
                speaker_index = state.next_speaker % len(ordered)
                speaker = ordered[speaker_index]
            latest = new_cues[-1] if new_cues else (context.recent_subtitles[-1] if context.recent_subtitles else None)
            dramatic = diff_score >= 0.45 or bool(latest and _DRAMATIC.search(latest.text))
            text = await self._reaction_text(speaker, context, dramatic=dramatic, reason=reason)
            suggestion = None
            if chatty and dramatic:
                suggestion = {"action": "pause", "reason": "这一幕信息量有点大，要不要暂停聊两句？"}
            reaction = ProactiveReaction(
                persona_id=speaker["persona_id"], persona_name=speaker.get("name", "影伴"),
                text=text, emotion="surprised" if dramatic else "amused",
                playback_ms=context.position_ms, style="scroll", control_suggestion=suggestion,
            )
            state.last_emitted = self.clock()
            state.next_speaker = (speaker_index + 1) % len(ordered)
            state.seen_cues.update(_cue_key(cue) for cue in context.recent_subtitles)
            if len(state.seen_cues) > 1000:
                state.seen_cues = {_cue_key(cue) for cue in context.recent_subtitles}
            return [reaction]

    async def _reaction_text(
        self, persona: dict[str, Any], context: WatchContextSnapshot, *, dramatic: bool, reason: str,
    ) -> str:
        name = persona.get("name", "影伴")
        style = persona.get("speaking_style", "")
        if slot_available(self.llm_client, "chat"):
            comments = viewer_material(context)
            material = context.prompt_block + f"\n触发来源：{reason}"
            if comments:
                material += "\n" + comments
            messages = [
                {"role": "system", "content": (
                    f"你是{name}。人设：{persona.get("system_persona", "")}"
                    f"。说话风格：{style or '自然简短'}。根据已见内容给一句中文陪看反应，不超过50字。"
                    "只扮演你自己，不代替其他角色发言；不剧透、不猜后续、不执行播放控制。"
                    "像在旁边看到一个细节忍不住接一句，表情或小动作适可而止，不套话，不用 Markdown。"
                    + (VIEWER_RULE if comments else "")
                )},
                {"role": "user", "content": material},
            ]
            try:
                raw = await asyncio.wait_for(self.llm_client.complete("chat", messages), timeout=10.0)
                if isinstance(raw, str) and raw.strip() and not echoes_viewer(context, raw):
                    return raw.strip()[:96]
            except Exception:
                pass
        if any(word in style.lower() for word in ("理性", "冷静", "严谨", "分析", "rational")):
            return f"{name}的小观察：这幕信息量不小，先留意已经出现的细节。"
        if any(word in style.lower() for word in ("活泼", "吐槽", "俏皮", "chatty")):
            return f"哇，{name}的吐槽雷达响了！" + ("这一幕好有张力～" if dramatic else "这句有点东西，接着看～")
        return f"{name}陪你盯住这一幕，信息量有点大！" if dramatic else f"{name}先记下这句，咱们接着看，不急着猜后面。"

    def forget_session(self, session_id: str) -> None:
        """Release scheduler state when a room closes."""
        self._states.pop(session_id, None)
        self._locks.pop(session_id, None)
