"""Companion and multi-persona watch-room WebSocket sessions."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import closing, suppress
from dataclasses import dataclass, field
from math import isfinite
from time import time
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from app.auth import verify_ws_token
from app.schemas.common import WsEnvelope
from app.watch.models import (
    ProactiveReaction, WatchKeyframeUpdate, WatchProactiveModeUpdate,
    WatchServiceProtocol, WatchStateUpdate, WatchSubtitleWindowUpdate,
)

router = APIRouter()
logger = logging.getLogger(__name__)
Emit = Callable[[str, dict], Awaitable[None]]
_WATCH_UPDATES = {
    "watch.state": WatchStateUpdate,
    "watch.subtitle_window": WatchSubtitleWindowUpdate,
    "watch.keyframe": WatchKeyframeUpdate,
    "watch.proactive_mode": WatchProactiveModeUpdate,
}
_SPEAKER_EVENTS = {
    "chat.status", "chat.delta", "chat.done", "avatar.command", "voice.chunk", "tool.call",
}


class _ChatPayload(BaseModel):
    text: str = Field(min_length=1)
    request_tts: bool = False
    episode_progress: dict | str | None = None
    use_tools: bool = Field(default=True, strict=True)
    watch_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    target_persona_id: str | None = Field(default=None, min_length=1, max_length=128)


class _InterruptPayload(BaseModel):
    turn_id: str = Field(min_length=1)


@dataclass
class _Turn:
    id: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)


def _authorized(websocket: WebSocket) -> bool:
    query_token = websocket.query_params.get("token")
    auth_header = websocket.headers.get("authorization", "")
    return verify_ws_token(query_token, websocket.app.state.settings) or (
        auth_header.startswith("Bearer ")
        and verify_ws_token(auth_header, websocket.app.state.settings)
    )


def _room_participants(websocket: WebSocket, service: WatchServiceProtocol, room_id: str) -> list[dict]:
    """Resolve active speakers from the service, with names from persona rows."""
    participants = []
    with closing(websocket.app.state.db.connect()) as conn:
        for participant in service.list_participants(room_id):
            if participant.get("active") is False:
                continue
            row = conn.execute(
                "SELECT id, name FROM personas WHERE id = ?", (participant.get("persona_id"),),
            ).fetchone()
            if row is not None:
                participants.append({
                    "persona_id": row["id"], "name": row["name"],
                    "role_order": participant.get("role_order", 0),
                })
    return sorted(participants, key=lambda item: item["role_order"])


async def _emit_reactions(emit: Emit, watch_session_id: str, reactions: list[ProactiveReaction]) -> None:
    for reaction in reactions:
        speaker = {
            "watch_session_id": watch_session_id,
            "persona_id": reaction.persona_id, "persona_name": reaction.persona_name,
        }
        await emit("danmaku.push", {
            **speaker, "text": reaction.text, "emotion": reaction.emotion,
            "playback_ms": reaction.playback_ms, "style": reaction.style,
        })
        await emit("avatar.command", {
            **speaker, "emotion": reaction.emotion, "intensity": 0.55,
            "gesture": "nod", "look_at": "screen", "speaking": False,
        })
        if reaction.control_suggestion is not None:
            await emit("watch.control_suggestion", {**reaction.control_suggestion, **speaker})


@router.websocket("/ws/v1/session/{persona_id}")
async def companion_session(websocket: WebSocket, persona_id: str) -> None:
    if not _authorized(websocket):
        await websocket.close(code=4401)
        return
    with closing(websocket.app.state.db.connect()) as conn:
        exists = conn.execute("SELECT 1 FROM personas WHERE id = ?", (persona_id,)).fetchone()
    if exists is None:
        await websocket.close(code=4404)
        return
    await _serve_session(websocket, persona_id=persona_id)


@router.websocket("/ws/v1/watch/room/{watch_session_id}")
async def watch_room_session(websocket: WebSocket, watch_session_id: str) -> None:
    if not _authorized(websocket):
        await websocket.close(code=4401)
        return
    service = getattr(websocket.app.state, "watch_service", None)
    if service is None or service.get_session(watch_session_id) is None:
        await websocket.close(code=4404)
        return
    participants = _room_participants(websocket, service, watch_session_id)
    if not participants:
        await websocket.close(code=4404)
        return
    await _serve_session(websocket, room_id=watch_session_id, participants=participants)


async def _serve_session(
    websocket: WebSocket, *, persona_id: str | None = None,
    room_id: str | None = None, participants: list[dict] | None = None,
) -> None:
    state = websocket.app.state
    session_id = str(uuid4())
    orchestrator = state.chat_orchestrator
    watch_service: WatchServiceProtocol | None = getattr(state, "watch_service", None)
    if watch_service is not None:
        orchestrator.watch_service = watch_service
    send_lock = asyncio.Lock()
    active: _Turn | None = None
    tasks: dict[asyncio.Task[None], _Turn] = {}
    watch_tasks: set[asyncio.Task[None]] = set()
    watch_versions: dict[str, int] = {}
    participating = {item["persona_id"] for item in participants or []}
    if persona_id is not None:
        participating.add(persona_id)
    connected = True
    await websocket.accept()

    async def emit(event_type: str, payload: dict) -> None:
        envelope = WsEnvelope(type=event_type, id=str(uuid4()), ts=time(), payload=payload)
        async with send_lock:
            if connected:
                if (log := getattr(state, "diagnostic_log", None)) is not None:
                    log.websocket(event_type, payload)
                await websocket.send_json(envelope.model_dump(mode="json"))

    async def send_error(code: str, message: str, retryable: bool = False) -> None:
        await emit("error", {"code": code, "message": message, "retryable": retryable})

    async def validate_watch_session(watch_id: str) -> bool:
        if watch_service is None:
            await send_error("watch_unavailable", "Watch sessions are unavailable")
            return False
        if room_id is not None and watch_id != room_id:
            await send_error("invalid_watch_session", "Expected this room watch_session_id")
            return False
        session = watch_service.get_session(watch_id)
        if session is None:
            await send_error("watch_session_not_found", "Watch session not found")
            return False
        if persona_id is not None and session.get("persona_id") != persona_id:
            members = watch_service.list_participants(watch_id)
            if not any(item.get("persona_id") == persona_id for item in members):
                await send_error("invalid_watch_session", "Persona is not in this watch session")
                return False
        return True

    async def run_turn(
        turn: _Turn, payload: _ChatPayload, previous_turn: _Turn | None, speakers: list[dict],
    ) -> None:
        remarks: list[dict[str, str]] = []
        try:
            if previous_turn is not None:
                await previous_turn.finished.wait()
            if not connected or turn.cancel.is_set():
                return
            for index, participant in enumerate(speakers):
                if turn.cancel.is_set() or not connected:
                    break
                pid = participant["persona_id"]
                participating.add(pid)

                async def emit_turn(event_type: str, data: dict) -> None:
                    if room_id is not None and event_type in _SPEAKER_EVENTS:
                        data = {
                            **data, "persona_id": pid, "persona_name": participant["name"],
                            "watch_session_id": room_id,
                        }
                    await emit(event_type, data)
                    if event_type == "chat.done" and index == len(speakers) - 1:
                        # Permit replacement while the last speaker consolidates memory.
                        turn.finished.set()

                result = await orchestrator.handle_chat_turn(
                    pid, session_id, payload.text, request_tts=payload.request_tts,
                    episode_progress=payload.episode_progress, use_tools=payload.use_tools,
                    watch_session_id=room_id or payload.watch_session_id,
                    room_context=list(remarks) if room_id is not None else None,
                    emit=emit_turn, cancel_event=turn.cancel, turn_id=turn.id,
                )
                if result["interrupted"]:
                    break
                remarks.append({
                    "persona_id": pid, "persona_name": participant["name"],
                    "text": result["full_text"],
                })
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning("Chat turn failed (%s)", type(exc).__name__)
            with suppress(WebSocketDisconnect):
                await send_error("chat_failed", "Could not complete the chat turn", retryable=True)
        finally:
            turn.finished.set()

    def reap_task(task: asyncio.Task[None]) -> None:
        tasks.pop(task, None)
        watch_tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("Session task failed (%s)", type(exc).__name__)

    async def run_watch(
        update: WatchStateUpdate | WatchSubtitleWindowUpdate | WatchKeyframeUpdate,
        event_type: str, version: int,
    ) -> None:
        assert watch_service is not None
        try:
            if isinstance(update, WatchKeyframeUpdate):
                loop = asyncio.get_running_loop()
                started = loop.time()
                result = await watch_service.ingest_keyframe(update)
                # Legacy services return only session data; never infer recognition from receipt.
                status = result.get("vision_status")
                if status in ("ready", "unavailable", "timeout", "failed", "empty", "duplicate"):
                    await emit("watch.vision", {
                        "watch_session_id": update.watch_session_id, "position_ms": update.position_ms,
                        "status": status, "duration_ms": int((loop.time() - started) * 1000),
                    })
            reactions = await watch_service.maybe_generate_proactive(
                update.watch_session_id, persona_id=persona_id,
                reason=event_type.removeprefix("watch."),
                diff_score=update.diff_score if isinstance(update, WatchKeyframeUpdate) else 0.0,
            )
            # A new mode takes effect immediately and invalidates older reactions.
            if connected and watch_versions.get(update.watch_session_id, 0) == version:
                await _emit_reactions(emit, update.watch_session_id, reactions)
        except (LookupError, ValueError):
            await send_error("invalid_watch_payload", "Could not apply the watch update")
        except Exception as exc:
            logger.warning("Watch update failed (%s)", type(exc).__name__)
            await send_error("watch_failed", "Could not process the watch update", retryable=True)

    try:
        while True:
            frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            try:
                message = WsEnvelope.model_validate_json(frame.get("text") or "", strict=True)
                if not message.id.strip() or (
                    isinstance(message.ts, float) and not isfinite(message.ts)
                ):
                    raise ValueError
            except (ValidationError, ValueError):
                await send_error("invalid_message", "Expected a valid WebSocket envelope")
                continue

            if message.type == "chat.send":
                try:
                    payload = _ChatPayload.model_validate(message.payload, strict=True)
                    if not payload.text.strip() or any(
                        value is not None and not value.strip()
                        for value in (payload.watch_session_id, payload.target_persona_id)
                    ):
                        raise ValueError
                except (ValidationError, ValueError):
                    await send_error("invalid_payload", "Expected non-empty text and valid chat options")
                    continue
                watch_id = payload.watch_session_id or room_id
                if watch_id is not None and not await validate_watch_session(watch_id):
                    continue
                if room_id is not None:
                    assert watch_service is not None
                    speakers = _room_participants(websocket, watch_service, room_id)
                    if payload.target_persona_id is not None:
                        speakers = [item for item in speakers if item["persona_id"] == payload.target_persona_id]
                    if not speakers:
                        await send_error("invalid_target_persona", "Expected an active room participant")
                        continue
                else:
                    if payload.target_persona_id not in (None, persona_id):
                        await send_error("invalid_target_persona", "Expected this companion persona_id")
                        continue
                    speakers = [{"persona_id": persona_id, "name": ""}]
                previous_turn = active
                if previous_turn is not None and not previous_turn.finished.is_set():
                    previous_turn.cancel.set()
                turn_id = message.id if message.id.strip() and len(message.id) <= 128 else str(uuid4())
                active = _Turn(turn_id)
                task = asyncio.create_task(run_turn(active, payload, previous_turn, speakers))
                tasks[task] = active
                task.add_done_callback(reap_task)
            elif message.type == "audio.interrupt":
                try:
                    interrupt = _InterruptPayload.model_validate(message.payload, strict=True)
                    if not interrupt.turn_id.strip():
                        raise ValueError
                except (ValidationError, ValueError):
                    await send_error("invalid_payload", "Expected an interrupt turn_id")
                    continue
                if active is not None and active.id == interrupt.turn_id and not active.finished.is_set():
                    active.cancel.set()
            elif message.type in _WATCH_UPDATES:
                try:
                    update = _WATCH_UPDATES[message.type].model_validate(message.payload, strict=True)
                    if not update.watch_session_id.strip():
                        raise ValueError
                    if isinstance(update, WatchSubtitleWindowUpdate) and any(
                        cue.end_ms < cue.start_ms for cue in update.cues
                    ):
                        raise ValueError
                except (ValidationError, ValueError):
                    await send_error("invalid_payload", "Expected a valid watch update")
                    continue
                if not await validate_watch_session(update.watch_session_id):
                    continue
                assert watch_service is not None
                try:
                    if isinstance(update, WatchProactiveModeUpdate):
                        watch_service.set_proactive_mode(update.watch_session_id, update.mode)
                        watch_versions[update.watch_session_id] = watch_versions.get(update.watch_session_id, 0) + 1
                        continue
                    if isinstance(update, WatchStateUpdate):
                        watch_service.update_state(update)
                    elif isinstance(update, WatchSubtitleWindowUpdate):
                        watch_service.ingest_subtitle_window(update)
                except (LookupError, ValueError):
                    await send_error("invalid_watch_payload", "Could not apply the watch update")
                    continue
                except Exception as exc:
                    logger.warning("Watch update failed (%s)", type(exc).__name__)
                    await send_error("watch_failed", "Could not process the watch update", retryable=True)
                    continue
                task = asyncio.create_task(run_watch(update, message.type, watch_versions.get(update.watch_session_id, 0)))
                watch_tasks.add(task)
                task.add_done_callback(reap_task)
            else:
                await send_error("unknown_message_type", "Unsupported WebSocket message type")
    except WebSocketDisconnect:
        pass
    finally:
        connected = False
        pending = tuple(tasks.items())
        for _, turn in pending:
            turn.cancel.set()
        watch_pending = tuple(watch_tasks)
        for task in watch_pending:
            task.cancel()
        if pending or watch_pending:
            # Drain provider cleanup and memory writes before flushing every persona.
            await asyncio.gather(*(task for task, _ in pending), *watch_pending, return_exceptions=True)
        for pid in sorted(participating):
            await orchestrator.consolidate_session(pid, session_id, force=True)
