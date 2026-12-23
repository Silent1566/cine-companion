"""Authenticated model slot configuration.

GET returns {"slots": [...]} with masked keys only. PUT accepts either one
slot object or {"slots": [slot objects]}; both return the full redacted list.
A new slot requires provider. Existing slots support partial updates: omitted
or null fields are preserved; api_key="" explicitly clears the saved key.
Batch slots must be unique; invalid configurations are rejected before writes.
"""

from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter
from starlette.concurrency import run_in_threadpool

from app.llm.router import ModelRouter, SlotConfig

router = APIRouter(prefix="/api/v1")
Slot = Literal["chat", "vision", "memory", "embedding", "tts", "stt", "tmdb", "douban"]


class SlotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot: Slot
    provider: str | None = Field(default=None, min_length=1)
    base_url: str | None = None
    model: str | None = None
    api_key: SecretStr | None = None
    options: dict | None = None

    def apply(self, current: SlotConfig | None) -> SlotConfig:
        if current is None:
            if not self.provider:
                raise HTTPException(status_code=422, detail="provider is required for a new slot")
            current = SlotConfig(self.slot, self.provider)
        values = self.model_dump(exclude_none=True, exclude={"slot", "api_key"})
        if self.api_key is not None:
            values["api_key"] = self.api_key.get_secret_value()
        return replace(current, **values)


class SlotUpdates(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slots: list[SlotUpdate] = Field(min_length=1)


updates_adapter = TypeAdapter(SlotUpdate | SlotUpdates)


@router.get("/config/providers")
def list_providers(request: Request) -> dict:
    return {"slots": request.app.state.model_router.list_redacted()}


def _save_slots(model_router: ModelRouter, updates: list[SlotUpdate]) -> dict:
    if len({update.slot for update in updates}) != len(updates):
        raise HTTPException(status_code=422, detail="Each provider slot may appear only once")
    # Validate every update before writing; never inherit another slot’s credentials.
    configs = [update.apply(model_router.get_configured_slot(update.slot)) for update in updates]
    for config in configs:
        model_router.upsert_slot(config)
    return {"slots": model_router.list_redacted()}


@router.put("/config/providers")
async def put_providers(request: Request) -> dict:
    """Accept one slot object or {"slots": [...]}; return the full redacted list.

    New slots require provider. Omit api_key (or send null) to preserve it; send
    an empty string to clear it. Other omitted/null fields are also preserved.
    """
    try:
        parsed = updates_adapter.validate_python(await request.json())
    except ValueError:
        # Framework validation errors can echo the raw input (including api_key).
        raise HTTPException(status_code=422, detail="Invalid provider configuration") from None
    updates = parsed.slots if isinstance(parsed, SlotUpdates) else [parsed]
    return await run_in_threadpool(_save_slots, request.app.state.model_router, updates)
