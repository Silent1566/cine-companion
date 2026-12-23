"""The unified companion session WebSocket."""

import asyncio
import logging
from contextlib import closing, suppress
from dataclasses import dataclass, field
from math import isfinite
from time import time
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError

from app.auth import verify_ws_token
from app.schemas.common import WsEnvelope

router = APIRouter()
logger = logging.getLogger(__name__)


class _ChatPayload(BaseModel):
    text: str = Field(min_length=1)
    request_tts: bool = False
    episode_progress: dict | str | None = None


class _InterruptPayload(BaseModel):
    turn_id: str = Field(min_length=1)


@dataclass
class _Turn:
    id: str
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)


@router.websocket("/ws/v1/session/{persona_id}")
async def companion_session(websocket: WebSocket, persona_id: str) -> None:
    state = websocket.app.state
    token = (
        websocket.query_params.get("token")
        or websocket.headers.get("authorization")
    )
    if not verify_ws_token(token, state.settings):
        await websocket.close(code=4401)
        return
    with closing(state.db.connect()) as conn:
        exists = conn.execute(
            "SELECT 1 FROM personas WHERE id = ?", (persona_id,),
        ).fetchone()
    if exists is None:
        await websocket.close(code=4404)
        return

    session_id = str(uuid4())
    send_lock = asyncio.Lock()
    active: _Turn | None = None
    tasks: set[asyncio.Task[None]] = set()
    connected = True
    await websocket.accept()

    async def emit(event_type: str, payload: dict) -> None:
        envelope = WsEnvelope(
            type=event_type, id=str(uuid4()), ts=time(), payload=payload,
        )
        async with send_lock:
            if connected:
                await websocket.send_json(envelope.model_dump(mode="json"))

    async def send_error(
        code: str, message: str, retryable: bool = False,
    ) -> None:
        await emit("error", {
            "code": code, "message": message, "retryable": retryable,
        })

    async def run_turn(turn: _Turn, payload: _ChatPayload) -> None:
        async def emit_turn(event_type: str, data: dict) -> None:
            await emit(event_type, data)
            if event_type == "chat.done":
                # A new turn may start while the memory update runs.
                turn.finished.set()

        try:
            await state.chat_orchestrator.handle_chat_turn(
                persona_id,
                session_id,
                payload.text,
                request_tts=payload.request_tts,
                episode_progress=payload.episode_progress,
                emit=emit_turn,
                cancel_event=turn.cancel,
                turn_id=turn.id,
            )
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.warning("Chat turn failed (%s)", type(exc).__name__)
            with suppress(WebSocketDisconnect):
                await send_error(
                    "chat_failed", "Could not complete the chat turn",
                    retryable=True,
                )
        finally:
            turn.finished.set()

    def reap_task(task: asyncio.Task[None]) -> None:
        tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("Session task failed (%s)", type(exc).__name__)

    async def stop_active() -> None:
        if active is not None and not active.finished.is_set():
            active.cancel.set()
            await active.finished.wait()

    try:
        while True:
            frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            try:
                message = WsEnvelope.model_validate_json(
                    frame.get("text") or "", strict=True,
                )
                if not message.id.strip() or (
                    isinstance(message.ts, float) and not isfinite(message.ts)
                ):
                    raise ValueError
            except (ValidationError, ValueError):
                await send_error(
                    "invalid_message", "Expected a valid WebSocket envelope",
                )
                continue

            if message.type == "chat.send":
                try:
                    payload = _ChatPayload.model_validate(
                        message.payload, strict=True,
                    )
                    if not payload.text.strip():
                        raise ValueError
                except (ValidationError, ValueError):
                    await send_error(
                        "invalid_payload", "Expected non-empty text and valid chat options",
                    )
                    continue
                await stop_active()
                active = _Turn(message.id)
                task = asyncio.create_task(run_turn(active, payload))
                tasks.add(task)
                task.add_done_callback(reap_task)
            elif message.type == "audio.interrupt":
                try:
                    interrupt = _InterruptPayload.model_validate(
                        message.payload, strict=True,
                    )
                except ValidationError:
                    await send_error(
                        "invalid_payload", "Expected an interrupt turn_id",
                    )
                    continue
                if active is not None and active.id == interrupt.turn_id:
                    active.cancel.set()
            else:
                await send_error(
                    "unknown_message_type", "Unsupported WebSocket message type",
                )
    except WebSocketDisconnect:
        pass
    finally:
        connected = False
        if active is not None:
            active.cancel.set()
        pending = tuple(tasks)
        for task in pending:
            if not task.done() and not task.cancelling():
                task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
