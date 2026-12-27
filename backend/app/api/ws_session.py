"""Companion and multi-persona watch-room WebSocket sessions."""

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable
from contextlib import closing, suppress
from dataclasses import dataclass, field
from math import isfinite
from time import perf_counter, time
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.auth import verify_ws_token
from app.schemas.common import WsEnvelope
from app.watch.buddy import BuddyThread, BuddyTurn, asks_ahead
from app.cine.film_intent import classify_field, supports_direct
from app.cine.film_types import FilmDetails, FilmPoint
from app.watch.vision import TextBackup
from app.watch.local_ocr import read_local_strip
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
_SUBTITLE_SAMPLE_INTERVAL_MS = 1200
_VISION_STATUSES = ("ready", "unavailable", "timeout", "failed", "empty", "duplicate")
_VISION_SOURCES = ("hard", "imported", "none")


class _ChatPayload(BaseModel):
    text: str = Field(min_length=1)
    request_tts: bool = False
    episode_progress: dict | str | None = None
    use_tools: bool = Field(default=True, strict=True)
    watch_session_id: str | None = Field(default=None, min_length=1, max_length=128)
    target_persona_id: str | None = Field(default=None, min_length=1, max_length=128)
    reply_to: str | None = Field(default=None, min_length=1, max_length=128)
    intent: str = Field(default="plot", pattern="^(plot|visual|metadata|chat|follow)$")
    parallel_fallback: bool = Field(default=False, strict=True)
    episode_overview: str = Field(default="", max_length=512)
    film_details: FilmDetails | None = None

    @field_validator("film_details", mode="wrap")
    @classmethod
    def optional_details(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            return None  # A malformed optional cache must not discard the chat turn.


class _InterruptPayload(BaseModel):
    turn_id: str = Field(min_length=1)


@dataclass
class _WatchSnapshot:
    revision: int = 0
    pc: bool = False
    frame_ready: asyncio.Event | None = None
    backup: TextBackup | None = None
    buddy: BuddyThread | None = None
    user_turn: bool = False
    subtitle_received: int = 0
    subtitle_accepted: int | None = None
    vision: tuple[str, str, bool, int, str] = ("not_requested", "none", False, 0, "none")
    strip_ocr: str = "not_requested"
    duration_ms: int = 0
    solo_pc: bool = False
    cancel: asyncio.Event | None = None

    def retire(self):
        if self.cancel:
            self.cancel.set()
        if self.backup:
            self.backup.close()
        if self.frame_ready:
            self.frame_ready.set()


@dataclass
class _Turn:
    id: str
    started: float = field(default_factory=perf_counter)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)

    async def wait_for(self, gate: asyncio.Event) -> None:
        if gate.is_set() or self.cancel.is_set():
            return
        tasks = (asyncio.create_task(gate.wait()), asyncio.create_task(self.cancel.wait()))
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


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
    film = getattr(state, "film", None)
    watch_service: WatchServiceProtocol | None = getattr(state, "watch_service", None)
    if watch_service is not None:
        orchestrator.watch_service = watch_service
    send_lock = asyncio.Lock()
    active: _Turn | None = None
    tasks: dict[asyncio.Task[None], _Turn] = {}
    watch_tasks: set[asyncio.Task[None]] = set()
    watch_versions: dict[str, int] = {}
    snapshots: dict[str, _WatchSnapshot] = {}
    # A seek can open a replacement socket before the old socket finishes.
    # Only the owner of the most recently applied state may use or release it.
    if not hasattr(state, "pc_watch_owners"):
        state.pc_watch_owners = {}
    owners: dict[str, _WatchSnapshot] = state.pc_watch_owners

    def drop_pc_snapshot(sid: str) -> None:
        pc_ready.discard(sid)
        snapshot = snapshots.get(sid)
        if snapshot is None or not snapshot.pc:
            return
        del snapshots[sid]
        snapshot.retire()
        if snapshot.buddy is not None:
            snapshot.buddy.close()
        if owners.get(sid) is snapshot:
            del owners[sid]
            if film:
                film.forget(sid)
            if watch_service is not None:
                watch_service.invalidate_pc_snapshot(sid)

    # Only a successfully applied PC state can authorize the next question.
    pc_ready: set[str] = set()
    participating = {item["persona_id"] for item in participants or []}
    if persona_id is not None:
        participating.add(persona_id)
    connected = True
    await websocket.accept()

    async def send_locked(event_type: str, payload: dict) -> None:
        envelope = WsEnvelope(type=event_type, id=str(uuid4()), ts=time(), payload=payload)
        if (log := getattr(state, "diagnostic_log", None)) is not None:
            log.websocket(event_type, payload)
        await websocket.send_json(envelope.model_dump(mode="json"))

    async def emit(event_type: str, payload: dict) -> None:
        async with send_lock:
            if connected:
                await send_locked(event_type, payload)

    async def send_error(
        code: str, message: str, retryable: bool = False, *, turn_id: str | None = None,
    ) -> None:
        payload = {"code": code, "message": message, "retryable": retryable}
        if turn_id is not None:
            payload["turn_id"] = turn_id
        await emit("error", payload)

    async def validate_watch_session(watch_id: str, *, turn_id: str | None = None) -> bool:
        if watch_service is None:
            await send_error("watch_unavailable", "Watch sessions are unavailable", turn_id=turn_id)
            return False
        if room_id is not None and watch_id != room_id:
            await send_error("invalid_watch_session", "Expected this room watch_session_id", turn_id=turn_id)
            return False
        session = watch_service.get_session(watch_id)
        if session is None:
            await send_error("watch_session_not_found", "Watch session not found", turn_id=turn_id)
            return False
        if turn_id is not None and session.get("ended_at") is not None:
            await send_error("invalid_watch_session", "Watch session has ended", turn_id=turn_id)
            return False
        if persona_id is not None and session.get("persona_id") != persona_id:
            members = watch_service.list_participants(watch_id)
            if not any(item.get("persona_id") == persona_id for item in members):
                await send_error("invalid_watch_session", "Persona is not in this watch session", turn_id=turn_id)
                return False
        if turn_id is not None and session.get("client_type") == "webhtv_pc" and (
            watch_id not in pc_ready or owners.get(watch_id) is not snapshots.get(watch_id)
        ):
            await send_error(
                "watch_state_required", "Sync playback before asking again", retryable=True, turn_id=turn_id,
            )
            return False
        return True

    async def run_turn(
        turn: _Turn, payload: _ChatPayload, previous_turn: _Turn | None, speakers: list[dict],
        snapshot: _WatchSnapshot | None,
    ) -> None:
        remarks: list[dict[str, str]] = []
        backup = snapshot.backup if snapshot else None
        priority = film if snapshot and snapshot.buddy and snapshot.solo_pc else None
        sid = room_id or payload.watch_session_id
        unbind = None
        if priority:
            priority.begin()
        try:
            if snapshot and snapshot.pc and sid and watch_service and not turn.cancel.is_set():
                unbind = watch_service.bind_pc_turn(sid, turn.cancel)
            standalone = (snapshot and snapshot.solo_pc and snapshot.buddy and payload.intent == "metadata"
                          and not payload.reply_to and not payload.parallel_fallback and not backup)
            # This PC snapshot already retired its predecessor. A standalone fact needs
            # neither its provider cleanup nor an unrelated frame. OCR keeps its old gate.
            if previous_turn is not None and not standalone:
                await turn.wait_for(previous_turn.finished)
            if snapshot is not None and snapshot.frame_ready is not None and not standalone:
                await turn.wait_for(snapshot.frame_ready)
                if snapshots.get(sid) is not snapshot:
                    return
            if not connected or turn.cancel.is_set():
                return
            if snapshot is not None and snapshot.pc and owners.get(room_id or payload.watch_session_id) is snapshot:
                logger.info(
                    "PC turn diagnostics subtitle_received=%d subtitle_accepted=%s "
                    "vision_status=%s vision_source=%s local_ocr=%s vision_duration_ms=%d "
                    "vision_reason=%s strip_ocr=%s",
                    snapshot.subtitle_received, snapshot.subtitle_accepted, *snapshot.vision, snapshot.strip_ocr,
                )
            for index, participant in enumerate(speakers):
                if turn.cancel.is_set() or not connected:
                    break
                pid = participant["persona_id"]
                participating.add(pid)
                thread = snapshot.buddy if snapshot else None
                if snapshot and snapshot.pc and owners.get(sid) is not snapshot:
                    return
                buddy = None
                if thread is not None and sid is not None and watch_service is not None:
                    field = None
                    if (snapshot.solo_pc and payload.intent == "metadata" and not payload.reply_to
                            and not payload.parallel_fallback and len(payload.text) <= 64
                            and not asks_ahead(payload.text)):
                        field = classify_field(payload.text)
                    if field and field != "role" and supports_direct(payload.text, field):
                        buddy = BuddyTurn(thread.guard, "", payload.text, payload.intent, backup, fact_field=field)
                    else:
                        buddy = thread.prepare(watch_service, sid, payload.text, payload.intent,
                                               payload.reply_to, payload.episode_overview,
                                               backup=backup if len(speakers) == 1 else None)
                    buddy.parallel_fallback = snapshot.solo_pc and payload.parallel_fallback
                    if snapshot.solo_pc:
                        buddy.timing.started = turn.started
                        if payload.intent == "metadata":
                            buddy.details = payload.film_details

                async def emit_turn(event_type: str, data: dict) -> None:
                    done = event_type == "chat.done"
                    if backup and done:
                        backup.close()
                    # A seek, session end or interrupt can overtake a queued send.
                    async with send_lock:
                        if not connected or (snapshot and snapshot.pc and owners.get(sid) is not snapshot):
                            turn.cancel.set()
                            return
                        if turn.cancel.is_set():
                            if done:
                                data["interrupted"] = True
                            elif event_type != "avatar.command" or data.get("speaking"):
                                return
                        timing = buddy.timing if buddy and snapshot.solo_pc else None
                        if done and timing:
                            data = {**data, "film_timing": timing.summary()}
                        if room_id is not None and event_type in _SPEAKER_EVENTS:
                            data = {**data, "persona_id": pid, "persona_name": participant["name"],
                                    "watch_session_id": room_id}
                        await send_locked(event_type, data)
                        if timing and event_type == "chat.delta" and timing.first_ms < 0 and data["delta"].strip():
                            timing.first_ms = timing.elapsed()
                        if done:
                            if thread and buddy and not data.get("interrupted") and not turn.cancel.is_set():
                                thread.answered(turn.id, payload.text, buddy, data["full_text"])
                            if index == len(speakers) - 1:
                                turn.finished.set()  # Permit replacement during memory consolidation.

                result = await orchestrator.handle_chat_turn(
                    pid, session_id, payload.text, request_tts=payload.request_tts,
                    episode_progress=payload.episode_progress, use_tools=payload.use_tools,
                    watch_session_id=room_id or payload.watch_session_id,
                    room_context=list(remarks) if room_id is not None else None,
                    emit=emit_turn, cancel_event=turn.cancel, turn_id=turn.id,
                    **({"buddy": buddy} if buddy is not None else {}),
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
                await send_error("chat_failed", "Could not complete the chat turn", retryable=True, turn_id=turn.id)
        finally:
            if unbind:
                unbind()
            if priority:
                priority.end()
            if backup:
                backup.close()
            turn.finished.set()

    def reap_task(task: asyncio.Task[None]) -> None:
        tasks.pop(task, None)
        watch_tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("Session task failed (%s)", type(exc).__name__)

    def schedule_private(sid: str, snapshot: _WatchSnapshot, score: float, local_line: str = "") -> None:
        thread = snapshot.buddy
        if thread is None or watch_service is None or not thread.playing or thread.typing:
            return
        if (thread.reaction and not thread.reaction.done()) or (active and not active.finished.is_set()):
            return
        version = watch_versions.get(sid, 0)

        def current() -> bool:
            latest = owners.get(sid)
            return bool(connected and latest is not None and latest.buddy is thread and not latest.user_turn
                        and thread.playing and not thread.typing and watch_versions.get(sid, 0) == version
                        and (active is None or active.finished.is_set()))

        async def generate() -> None:
            if not current():
                return
            context = watch_service.build_watch_context(sid)
            speakers = watch_service.list_participants(sid)
            if not speakers or context.proactive_mode == "quiet":
                return
            data = await thread.react(watch_service.llm_client, context, speakers[0], score, local_line)
            if data is None or not current() or thread.position - context.position_ms > 12_000:
                return
            room = watch_service.get_session(sid)
            if (not room or room["status"] != "active" or room["proactive_mode"] == "quiet"
                    or not any(p["persona_id"] == data["persona_id"] for p in room["participants"])):
                return
            thread.delivered(data)
            await emit("danmaku.push", {**data, "watch_session_id": sid})

        thread.reaction = asyncio.create_task(generate())
        watch_tasks.add(thread.reaction)
        thread.reaction.add_done_callback(reap_task)

    def sample_subtitle(data: dict) -> None:
        # Never feed this packet to a model, a frame waiter, a diary or a tool.
        sid = data.get("watch_session_id")
        current = snapshots.get(sid) if isinstance(sid, str) else None
        if (not current or owners.get(sid) is not current or not current.buddy or current.user_turn
                or sid != room_id or watch_service is None):
            return
        thread = current.buddy
        position = data.get("position_ms")
        if (type(position) is not int or position != thread.position or not thread.playing
                or (thread.ocr and not thread.ocr.done()) or position - thread.sample_at < _SUBTITLE_SAMPLE_INTERVAL_MS):
            return
        w, h, payload = data.get("width"), data.get("height"), data.get("gray8")
        if (type(w) is not int or type(h) is not int or not 320 <= w <= 1280 or not 24 <= h <= 288
                or not isinstance(payload, str) or len(payload) != ((w * h + 2) // 3) * 4):
            return
        try:
            pixels = base64.b64decode(payload, validate=True)
        except ValueError:
            return
        if len(pixels) != w * h:
            return
        thread.sample_at = position
        current.strip_ocr = "pending"

        async def recognize() -> None:
            try:
                line = await read_local_strip(w, h, pixels)
                status = "has_text" if line else "no_text"
            except Exception:
                line, status = "", "failed"
            latest = owners.get(sid)
            if (not connected or not latest or latest is not snapshots.get(sid) or latest.buddy is not thread
                    or latest.user_turn or (thread.ocr and thread.ocr.cancelling())
                    or not 0 <= thread.position - position <= 12_000):
                return
            latest.strip_ocr = status
            if not line:
                return
            watch_service.remember_ocr(sid, position, line)
            if position > thread.asked_at:
                schedule_private(sid, latest, 0.0, line)

        thread.ocr = asyncio.create_task(recognize())
        watch_tasks.add(thread.ocr)
        thread.ocr.add_done_callback(reap_task)

    async def run_watch(
        update: WatchStateUpdate | WatchSubtitleWindowUpdate | WatchKeyframeUpdate,
        event_type: str, version: int,
        snapshot: _WatchSnapshot, frame_ready: asyncio.Event | None,
        frame_id: str,
    ) -> None:
        assert watch_service is not None
        try:
            if snapshots.get(update.watch_session_id) is not snapshot:
                return
            if isinstance(update, WatchKeyframeUpdate):
                loop = asyncio.get_running_loop()
                started = loop.time()
                if snapshot.backup and frame_ready is snapshot.frame_ready:
                    result = await watch_service.ingest_keyframe(update, backup=snapshot.backup)
                else:
                    result = await watch_service.ingest_keyframe(update)
                if snapshots.get(update.watch_session_id) is not snapshot:
                    return
                # Legacy services return only session data; never infer recognition from receipt.
                status = result.get("vision_status")
                source = result.get("subtitle_source")
                duration_ms = int((loop.time() - started) * 1000)
                if frame_ready is not None and snapshot.frame_ready is frame_ready and owners.get(update.watch_session_id) is snapshot:
                    snapshot.vision = (
                        status if type(status) is str and status in (*_VISION_STATUSES, "stale") else "unknown",
                        source if status != "stale" and type(source) is str and source in _VISION_SOURCES else "none",
                        status != "stale" and result.get("local_ocr") is True, duration_ms,
                        "user_ask" if update.reason == "user_ask" else "change",
                    )
                if status == "stale":
                    return
                if status in _VISION_STATUSES:
                    feedback = {
                        "watch_session_id": update.watch_session_id, "position_ms": update.position_ms,
                        "status": status, "duration_ms": duration_ms,
                    }
                    if snapshot.pc and frame_id and len(frame_id) <= 128:
                        feedback["frame_id"] = frame_id
                    if result.get("local_ocr"):
                        feedback["local_ocr"] = True
                    if "timeline_revision" in update.model_fields_set:
                        feedback["timeline_revision"] = update.timeline_revision
                    if source in _VISION_SOURCES:
                        feedback.update(subtitle_source=source, has_description=bool(result.get("visual_description")))
                    await emit("watch.vision", feedback)
                if frame_ready is not None:
                    frame_ready.set()
            if snapshot.buddy is not None:
                if not snapshot.user_turn and not isinstance(update, WatchStateUpdate):
                    schedule_private(update.watch_session_id, snapshot, getattr(update, "diff_score", 0.0))
                return
            reactions = await watch_service.maybe_generate_proactive(
                update.watch_session_id, persona_id=persona_id,
                reason=event_type.removeprefix("watch."),
                diff_score=update.diff_score if isinstance(update, WatchKeyframeUpdate) else 0.0,
            )
            # A new mode takes effect immediately and invalidates older reactions.
            if (connected and watch_versions.get(update.watch_session_id, 0) == version
                    and snapshots.get(update.watch_session_id) is snapshot):
                async def emit_current(kind: str, data: dict) -> None:
                    if snapshot.revision:
                        data["timeline_revision"] = snapshot.revision
                    await emit(kind, data)

                await _emit_reactions(emit_current, update.watch_session_id, reactions)
        except (LookupError, ValueError):
            await send_error("invalid_watch_payload", "Could not apply the watch update")
        except Exception as exc:
            logger.warning("Watch update failed (%s)", type(exc).__name__)
            await send_error("watch_failed", "Could not process the watch update", retryable=True)
        finally:
            if frame_ready is not None:
                frame_ready.set()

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
                received = perf_counter()
                turn_id = message.id if len(message.id) <= 128 else str(uuid4())
                try:
                    payload = _ChatPayload.model_validate(message.payload, strict=True)
                    if not payload.text.strip() or any(
                        value is not None and not value.strip()
                        for value in (payload.watch_session_id, payload.target_persona_id)
                    ):
                        raise ValueError
                except (ValidationError, ValueError):
                    await send_error("invalid_payload", "Expected non-empty text and valid chat options", turn_id=turn_id)
                    continue
                watch_id = payload.watch_session_id or room_id
                if watch_id is not None and not await validate_watch_session(watch_id, turn_id=turn_id):
                    continue
                if room_id is not None:
                    assert watch_service is not None
                    speakers = _room_participants(websocket, watch_service, room_id)
                    if payload.target_persona_id is not None:
                        speakers = [item for item in speakers if item["persona_id"] == payload.target_persona_id]
                    if not speakers:
                        await send_error("invalid_target_persona", "Expected an active room participant", turn_id=turn_id)
                        continue
                else:
                    if payload.target_persona_id not in (None, persona_id):
                        await send_error("invalid_target_persona", "Expected this companion persona_id", turn_id=turn_id)
                        continue
                    speakers = [{"persona_id": persona_id, "name": ""}]
                if watch_id is not None:
                    pc_ready.discard(watch_id)
                previous_turn = active
                if previous_turn is not None and not previous_turn.finished.is_set():
                    previous_turn.cancel.set()
                active = _Turn(turn_id, started=received)
                snapshot = snapshots.get(watch_id) if watch_id else None
                if snapshot is not None and snapshot.buddy is not None:
                    snapshot.cancel = active.cancel
                    snapshot.buddy.hush()
                    if snapshot.buddy.ocr and not snapshot.buddy.ocr.done():
                        snapshot.buddy.ocr.cancel()
                    snapshot.user_turn = True
                task = asyncio.create_task(run_turn(active, payload, previous_turn, speakers, snapshot))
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
            elif message.type == "watch.subtitle_sample":
                sample_subtitle(message.payload)
            elif message.type == "watch.typing":
                sid = message.payload.get("watch_session_id")
                typing = message.payload.get("typing")
                snap = snapshots.get(sid) if isinstance(sid, str) else None
                if snap is not None and snap is owners.get(sid) and snap.buddy and isinstance(typing, bool):
                    snap.buddy.typing = typing
                    if typing:
                        snap.buddy.hush()
                        if film and snap.solo_pc:
                            film.pause(sid)
            elif message.type in _WATCH_UPDATES:
                target = room_id or message.payload.get("watch_session_id")
                replacing = message.type == "watch.state" and isinstance(target, str)
                try:
                    update = _WATCH_UPDATES[message.type].model_validate(message.payload, strict=True)
                    if not update.watch_session_id.strip():
                        raise ValueError
                    if isinstance(update, WatchSubtitleWindowUpdate) and any(
                        cue.end_ms < cue.start_ms for cue in update.cues
                    ):
                        raise ValueError
                except (ValidationError, ValueError):
                    if replacing:
                        drop_pc_snapshot(target)
                    await send_error("invalid_payload", "Expected a valid watch update")
                    continue
                if not await validate_watch_session(update.watch_session_id):
                    if replacing:
                        drop_pc_snapshot(target)
                    continue
                assert watch_service is not None
                try:
                    if isinstance(update, WatchProactiveModeUpdate):
                        watch_service.set_proactive_mode(update.watch_session_id, update.mode)
                        existing = snapshots.get(update.watch_session_id)
                        if existing and existing.buddy:
                            existing.buddy.hush()
                        watch_versions[update.watch_session_id] = watch_versions.get(update.watch_session_id, 0) + 1
                        continue
                    sid = update.watch_session_id
                    snapshot = snapshots.setdefault(sid, _WatchSnapshot())
                    if isinstance(update, WatchStateUpdate):
                        prior = owners.get(sid)
                        if snapshot.pc and prior is not snapshot:
                            raise ValueError("Obsolete playback socket")
                        if prior is not None and prior is not snapshot:
                            prior.retire()
                            if film:
                                film.forget(sid)
                            if prior.buddy:
                                prior.buddy.close()
                            watch_service.invalidate_pc_snapshot(sid)
                        applied = watch_service.update_state(update)
                        pc = applied.get("client_type") == "webhtv_pc"
                        if pc:
                            pc_ready.add(sid)
                        if pc or update.timeline_revision != snapshot.revision:
                            previous = snapshot
                            previous.retire()
                            snapshot = snapshots[sid] = _WatchSnapshot(update.timeline_revision, pc)
                            snapshot.duration_ms = applied.get("duration_ms") or update.duration_ms
                            snapshot.solo_pc = pc and len(applied.get("participants", [])) == 1
                        if pc:
                            thread = previous.buddy
                            if thread is not None and (previous.revision != update.timeline_revision
                                    or update.position_ms < thread.position or update.spoiler_guard is None):
                                if film:
                                    film.forget(sid)
                                thread.close()
                                thread = None
                            elif thread is not None and thread.guard != update.spoiler_guard:
                                # Changing policy is not a seek. Keep only pacing and a cue cutoff,
                                # never the previous answers, pending question or in-flight work.
                                thread.close()
                                thread = BuddyThread(
                                    update.spoiler_guard, update.position_ms, update.is_playing,
                                    asked_at=update.position_ms, last_attempt=thread.last_attempt,
                                    last_push=thread.last_push, sample_at=thread.sample_at,
                                )
                            if update.spoiler_guard is not None and room_id == sid:
                                thread = thread or BuddyThread(update.spoiler_guard, update.position_ms, update.is_playing)
                                thread.position = update.position_ms
                                thread.playing = update.is_playing
                                thread.typing = update.typing
                                if update.user_turn or update.typing or not update.is_playing:
                                    thread.hush()
                                    if film and snapshot.solo_pc:
                                        film.pause(sid)
                                if update.user_turn and thread.ocr and not thread.ocr.done():
                                    thread.ocr.cancel()
                                if thread is previous.buddy and previous.strip_ocr != "pending":
                                    snapshot.strip_ocr = previous.strip_ocr
                                snapshot.buddy = thread
                            snapshot.user_turn = update.user_turn
                            owners[sid] = snapshot
                    elif sid in owners and owners[sid] is not snapshot:
                        raise ValueError("Obsolete playback socket")
                    elif isinstance(update, WatchSubtitleWindowUpdate):
                        result = watch_service.ingest_subtitle_window(update)
                        if snapshot.pc:
                            snapshot.subtitle_received = len(update.cues)
                            accepted = result.get("accepted_cue_count") if isinstance(result, dict) else None
                            snapshot.subtitle_accepted = (
                                accepted if type(accepted) is int and 0 <= accepted <= snapshot.subtitle_received else None
                            )
                            if (film and snapshot.solo_pc and accepted and snapshot.buddy and snapshot.buddy.playing
                                    and len(result.get("participants", [])) == 1
                                    and not snapshot.user_turn and not snapshot.buddy.typing):
                                point = FilmPoint.from_ref(result.get("media_ref", {}), update.position_ms)
                                film.observe(sid, point, update.cues, snapshot.duration_ms)
                except (LookupError, ValueError):
                    if replacing:
                        drop_pc_snapshot(target)
                    await send_error("invalid_watch_payload", "Could not apply the watch update")
                    continue
                except Exception as exc:
                    if replacing:
                        drop_pc_snapshot(target)
                    logger.warning("Watch update failed (%s)", type(exc).__name__)
                    await send_error("watch_failed", "Could not process the watch update", retryable=True)
                    continue
                ready = None
                if snapshot.pc and isinstance(update, WatchKeyframeUpdate):
                    if snapshot.backup:
                        snapshot.backup.close()
                    wants_text = snapshot.buddy and snapshot.user_turn and update.reason == "user_ask" and update.read_screen_text
                    snapshot.backup = TextBackup() if wants_text else None
                    ready = snapshot.frame_ready = asyncio.Event()
                    snapshot.vision = ("pending", "none", False, 0, update.reason)
                task = asyncio.create_task(run_watch(
                    update, message.type, watch_versions.get(sid, 0), snapshot, ready, message.id,
                ))
                watch_tasks.add(task)
                task.add_done_callback(reap_task)
            else:
                await send_error("unknown_message_type", "Unsupported WebSocket message type")
    except WebSocketDisconnect:
        pass
    finally:
        for sid in tuple(snapshots):
            drop_pc_snapshot(sid)
        for snapshot in snapshots.values():
            if snapshot.frame_ready is not None:
                snapshot.frame_ready.set()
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
