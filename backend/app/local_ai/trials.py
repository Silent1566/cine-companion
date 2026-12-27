"""Bounded probes for the very same Ollama OpenAI endpoint used after activation."""

import json
from dataclasses import dataclass

import httpx

from app.llm.router import SlotConfig

from . import hardware

PROBE_SECONDS = 15
TICKET_SECONDS = 180


@dataclass(frozen=True)
class Trial:
    id: str
    expires: float
    previous: SlotConfig | None
    target: SlotConfig
    digest: str


@dataclass(frozen=True)
class Rollback:
    id: str
    previous: SlotConfig | None
    active: SlotConfig
    previous_digest: str | None


class ProbeFailure(Exception):
    """Only fixed reason codes may cross the diagnostics boundary."""


async def _read_json(response: httpx.Response, limit: int) -> dict:
    response.raise_for_status()
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > limit:
            raise ValueError("Oversized local response")
        data.extend(chunk)
    result = json.loads(data)
    if not isinstance(result, dict) or result.get("error") is not None:
        raise ValueError("Invalid local response")
    return result


async def installed_digest(client: httpx.AsyncClient, target: SlotConfig) -> str:
    base = hardware.OLLAMA_BASE_URL
    if target.base_url != f"{base}/v1":
        raise ProbeFailure("model_changed")
    try:
        async with client.stream("GET", f"{base}/api/tags", timeout=2, follow_redirects=False) as response:
            inventory = await _read_json(response, 1024 * 1024)
    except (httpx.HTTPError, ValueError):
        raise ProbeFailure("ollama_unavailable") from None
    for entry in inventory.get("models") or []:
        if isinstance(entry, dict) and entry.get("name") == target.model:
            digest = entry.get("digest")
            if not isinstance(digest, str) or not digest.strip() or len(digest) > 256:
                raise ProbeFailure("model_changed")
            return digest
    raise ProbeFailure("model_not_found")


async def probe(client: httpx.AsyncClient, target: SlotConfig) -> str:
    digest = await installed_digest(client, target)
    payload = {
        "model": target.model, "stream": False, "max_tokens": 128,
        "messages": [{"role": "user", "content": "Reply with a short readiness token."}],
    }
    async with client.stream("POST", f"{target.base_url}/chat/completions", json=payload,
                             timeout=PROBE_SECONDS, follow_redirects=False) as response:
        result = await _read_json(response, 64 * 1024)
    if result.get("model") != target.model:
        raise ProbeFailure("model_changed")
    choices = result.get("choices")
    first = choices[0] if isinstance(choices, list) and choices else None
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise ProbeFailure("empty_response")
    if await installed_digest(client, target) != digest:
        raise ProbeFailure("model_changed")
    return digest
