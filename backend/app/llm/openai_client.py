import json
import math
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, nullcontext

import httpx

from app.llm.router import LLMClient, ModelRouter, SlotConfig, SlotNotConfigured


class OpenAICompatClient(LLMClient):
    """OpenAI/Ollama text and embeddings; injected HTTP clients remain caller-owned."""

    def __init__(self, router: ModelRouter, http_client: httpx.AsyncClient | None = None) -> None:
        self.router = router
        self.http_client = http_client

    def _http(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        if self.http_client is not None:
            return nullcontext(self.http_client)  # The caller owns the injected client.
        return httpx.AsyncClient(timeout=60.0)

    @staticmethod
    def _headers(cfg: SlotConfig) -> dict[str, str]:
        return {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}

    async def _post(self, cfg: SlotConfig, path: str, body: dict) -> object:
        async with self._http() as client:
            response = await client.post(
                cfg.base_url.rstrip("/") + path, headers=self._headers(cfg), json=body,
            )
            response.raise_for_status()
            try:
                result = response.json()
            except (ValueError, TypeError) as exc:
                raise RuntimeError("Provider returned malformed JSON payload") from exc
            return result

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        cfg = self.router.get_slot(slot)
        body = {**cfg.options, "model": cfg.model, "messages": messages, "stream": False}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        result = await self._post(cfg, "/chat/completions", body)
        choices = result.get("choices") if isinstance(result, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise RuntimeError("Provider returned malformed completion payload")
        return content

    async def embed(self, text: str) -> list[float] | None:
        try:
            cfg = self.router.get_slot("embedding")
        except SlotNotConfigured:
            return None
        body = {**cfg.options, "model": cfg.model, "input": text}
        result = await self._post(cfg, "/embeddings", body)
        data = result.get("data") if isinstance(result, dict) else None
        embedding = data[0].get("embedding") if isinstance(data, list) and data and isinstance(data[0], dict) else None
        if not isinstance(embedding, list) or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            for value in embedding
        ):
            raise RuntimeError("Provider returned malformed embedding payload")
        return [float(value) for value in embedding]

    async def stream(self, slot: str, messages: list[dict]) -> AsyncIterator[str]:
        cfg = self.router.get_slot(slot)
        body = {**cfg.options, "model": cfg.model, "messages": messages, "stream": True}
        async with self._http() as client, client.stream(
            "POST", cfg.base_url.rstrip("/") + "/chat/completions",
            headers=self._headers(cfg), json=body,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line.removeprefix("data:").strip()
                if data == "[DONE]":
                    return
                if not data:
                    continue
                try:
                    event = json.loads(data)
                except (ValueError, TypeError) as exc:
                    raise RuntimeError("Provider returned malformed stream chunk") from exc
                if isinstance(event, dict) and "error" in event:
                    raise RuntimeError("Provider reported a streaming error")
                choices = event.get("choices") if isinstance(event, dict) else None
                if not isinstance(choices, list):
                    raise RuntimeError("Provider returned malformed stream chunk")
                if not choices:
                    continue
                choice = choices[0]
                delta = choice.get("delta") if isinstance(choice, dict) else None
                if not isinstance(delta, dict):
                    raise RuntimeError("Provider returned malformed stream chunk")
                content = delta.get("content")
                if content is not None and not isinstance(content, str):
                    raise RuntimeError("Provider returned malformed stream chunk")
                if content:
                    yield content
