"""Persist independent slots and resolve explicitly confirmed chat associations."""

import json
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass, field, replace
from typing import Protocol

from app.config import Settings
from app.db.database import Database
from app.llm.capabilities import ASSOCIATION_KEY, CAPABILITY_CATALOG, LINK_SLOTS, ModelAssociation, ModelTarget

SLOTS = ("chat", "vision", "memory", "embedding", "tts", "stt", "tmdb", "douban")


class LLMClient(Protocol):
    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str: ...

    def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]: ...

    async def embed(self, text: str) -> list[float] | None: ...


class ToolCallingUnsupported(RuntimeError):
    """Raised when the configured chat gateway rejects or does not support OpenAI tools."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ToolTurnResponse:
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


class SlotNotConfigured(ValueError):
    """A valid provider slot has no configuration or fallback."""


@dataclass(frozen=True)
class SlotConfig:
    slot: str
    provider: str
    base_url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    options: dict = field(default_factory=dict)
    association: ModelAssociation | None = None

    def __post_init__(self) -> None:
        if self.slot not in SLOTS:
            raise ValueError(f"Unknown provider slot: {self.slot}")

    @property
    def target(self) -> ModelTarget:
        return ModelTarget(provider=self.provider, base_url=self.base_url, model=self.model)

    def storage_options(self) -> dict:
        # The gateway receives options verbatim. Keep routing data separate except on disk.
        if ASSOCIATION_KEY in self.options:
            raise ValueError("Reserved provider option")
        if self.slot != "chat" or self.association is None:
            return self.options
        return {**self.options, ASSOCIATION_KEY: self.association.model_dump(exclude_none=True)}

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "SlotConfig":
        options = json.loads(row["options_json"])
        association = None
        if row["slot"] == "chat" and ASSOCIATION_KEY in options:
            try:
                association = ModelAssociation.model_validate(options.pop(ASSOCIATION_KEY))
                association.check(ModelTarget(provider=row["provider"], base_url=row["base_url"], model=row["model"]))
            except ValueError:
                # A malformed or stale grant must not restore even the legacy memory default.
                association = ModelAssociation(slots=())
        return cls(
            slot=row["slot"], provider=row["provider"],
            base_url=row["base_url"] or "", model=row["model"] or "",
            api_key=row["api_key_ref"] or "", options=options, association=association,
        )

    def redacted(self) -> dict:
        key = self.api_key
        masked = "****" if key else ""
        if len(key) >= 4:
            masked += key[-4:]
        data = {
            "slot": self.slot, "provider": self.provider,
            "base_url": self.base_url, "model": self.model, "options": self.options,
            "api_key_masked": masked, "has_api_key": bool(key),
        }
        if self.slot == "chat":
            hints = CAPABILITY_CATALOG.get(self.model)
            data["capabilities"] = hints or ["chat"]
            data["capability_source"] = "known" if hints else "unknown"
            if self.association is not None:
                data["association"] = self.association.model_dump(mode="json", exclude_none=True)
        return data


class ModelRouter:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def get_slot(self, slot: str) -> SlotConfig:
        configured = self.get_configured_slot(slot)
        if configured is not None:
            return configured
        if slot in LINK_SLOTS:
            chat = self.get_configured_slot("chat")
            if chat is not None and chat.association is not None:
                if slot in chat.association.slots:
                    # Chat completion options are not valid embedding/audio parameters.
                    return replace(chat, slot=slot, association=None, options={})
            elif slot == "memory":
                # Only pre-association configurations inherit the old memory default.
                return chat or self.get_slot("chat")
        if slot == "chat":
            chat = self._chat_from_env()
            if chat is not None:
                return chat
        raise SlotNotConfigured(f"Provider slot '{slot}' is not configured")

    def get_configured_slot(self, slot: str) -> SlotConfig | None:
        """Read only this persisted slot; do not apply environment or chat fallback."""
        if slot not in SLOTS:
            raise ValueError(f"Unknown provider slot: {slot}")
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM provider_configs WHERE slot = ?", (slot,)).fetchone()
        return SlotConfig.from_row(row) if row is not None else None

    def is_configured(self, slot: str) -> bool:
        """Report effective availability, including chat and environment fallbacks."""
        try:
            self.get_slot(slot)
        except SlotNotConfigured:
            return False
        return True

    @staticmethod
    def _chat_from_env() -> SlotConfig | None:
        # Require an endpoint and model; an API key is optional for local servers.
        url = os.getenv("CINE_CHAT_BASE_URL") or os.getenv("OPENAI_BASE_URL")
        model = os.getenv("CINE_CHAT_MODEL") or os.getenv("OPENAI_MODEL")
        if not url or not model:
            return None
        key = os.getenv("CINE_CHAT_API_KEY", os.getenv("OPENAI_API_KEY", ""))
        return SlotConfig("chat", "openai", url, model, key)

    def upsert_slot(self, cfg: SlotConfig) -> SlotConfig:
        with closing(self.db.connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO provider_configs(slot, provider, base_url, model, api_key_ref, options_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot) DO UPDATE SET
                    provider = excluded.provider, base_url = excluded.base_url,
                    model = excluded.model, api_key_ref = excluded.api_key_ref,
                    options_json = excluded.options_json, updated_at = CURRENT_TIMESTAMP
                """,
                (cfg.slot, cfg.provider, cfg.base_url, cfg.model, cfg.api_key, json.dumps(cfg.storage_options())),
            )
        return cfg

    def delete_slot(self, slot: str) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("DELETE FROM provider_configs WHERE slot = ?", (slot,))

    def list_redacted(self) -> list[dict]:
        with closing(self.db.connect()) as conn:
            rows = conn.execute("SELECT * FROM provider_configs ORDER BY slot")
            return [SlotConfig.from_row(row).redacted() for row in rows]
