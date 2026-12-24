"""Persist provider slots and resolve memory/vision through chat when absent."""

import json
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass, field
from typing import Protocol

from app.config import Settings
from app.db.database import Database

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

    def __post_init__(self) -> None:
        if self.slot not in SLOTS:
            raise ValueError(f"Unknown provider slot: {self.slot}")

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> "SlotConfig":
        return cls(
            slot=row["slot"], provider=row["provider"],
            base_url=row["base_url"] or "", model=row["model"] or "",
            api_key=row["api_key_ref"] or "", options=json.loads(row["options_json"]),
        )

    def redacted(self) -> dict:
        key = self.api_key
        masked = "****" if key else ""
        if len(key) >= 4:
            masked += key[-4:]
        return {
            "slot": self.slot, "provider": self.provider,
            "base_url": self.base_url, "model": self.model, "options": self.options,
            "api_key_masked": masked, "has_api_key": bool(key),
        }


class ModelRouter:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def get_slot(self, slot: str) -> SlotConfig:
        configured = self.get_configured_slot(slot)
        if configured is not None:
            return configured
        if slot in ("memory", "vision"):
            return self.get_slot("chat")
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
                (cfg.slot, cfg.provider, cfg.base_url, cfg.model, cfg.api_key, json.dumps(cfg.options)),
            )
        return cfg

    def delete_slot(self, slot: str) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("DELETE FROM provider_configs WHERE slot = ?", (slot,))

    def list_redacted(self) -> list[dict]:
        with closing(self.db.connect()) as conn:
            rows = conn.execute("SELECT * FROM provider_configs ORDER BY slot")
            return [SlotConfig.from_row(row).redacted() for row in rows]
