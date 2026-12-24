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
    use_tools: bool = Field(default=True, strict=True)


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
    query_token = websocket.query_params.get("token")
    auth_header = websocket.headers.get("authorization", "")
    if not (
        verify_ws_token(query_token, state.settings)
        or (
            auth_header.startswith("Bearer ")
            and verify_ws_token(auth_header, state.settings)
        )
    ):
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
    orchestrator = state.chat_orchestrator
    send_lock = asyncio.Lock()
    active: _Turn | None = None
    tasks: dict[asyncio.Task[None], _Turn] = {}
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

    async def run_turn(
        turn: _Turn, payload: _ChatPayload, previous_turn: _Turn | None,
    ) -> None:
        async def emit_turn(event_type: str, data: dict) -> None:
            await emit(event_type, data)
            if event_type == "chat.done":
                # A new turn may start while the memory update runs.
                turn.finished.set()

        try:
            if previous_turn is not None:
                await previous_turn.finished.wait()
            if not connected:
                return
            await orchestrator.handle_chat_turn(
                persona_id,
                session_id,
                payload.text,
                request_tts=payload.request_tts,
                episode_progress=payload.episode_progress,
                use_tools=payload.use_tools,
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
        tasks.pop(task, None)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error("Session task failed (%s)", type(exc).__name__)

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
                previous_turn = active
                if previous_turn is not None and not previous_turn.finished.is_set():
                    previous_turn.cancel.set()
                active = _Turn(message.id)
                task = asyncio.create_task(run_turn(active, payload, previous_turn))
                tasks[task] = active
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
                if (
                    active is not None and active.id == interrupt.turn_id
                    and not active.finished.is_set()
                ):
                    active.cancel.set()
            else:
                await send_error(
                    "unknown_message_type", "Unsupported WebSocket message type",
                )
    except WebSocketDisconnect:
        pass
    finally:
        connected = False
        pending = tuple(tasks.items())
        for _, turn in pending:
            turn.cancel.set()
        if pending:
            # Drain provider cleanup and any memory write before the close flush.
            await asyncio.gather(
                *(task for task, _ in pending), return_exceptions=True,
            )
        await orchestrator.consolidate_session(persona_id, session_id, force=True)
