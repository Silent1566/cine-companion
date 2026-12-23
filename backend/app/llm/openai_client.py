import json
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

    async def _post(self, cfg: SlotConfig, path: str, body: dict) -> dict:
        async with self._http() as client:
            response = await client.post(
                cfg.base_url.rstrip("/") + path, headers=self._headers(cfg), json=body,
            )
            response.raise_for_status()
            return response.json()

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        cfg = self.router.get_slot(slot)
        body = {**cfg.options, "model": cfg.model, "messages": messages, "stream": False}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        result = await self._post(cfg, "/chat/completions", body)
        content = result["choices"][0]["message"].get("content")
        if not isinstance(content, str):
            raise RuntimeError("Provider returned no text completion")
        return content

    async def embed(self, text: str) -> list[float] | None:
        try:
            cfg = self.router.get_slot("embedding")
        except SlotNotConfigured:
            return None
        body = {**cfg.options, "model": cfg.model, "input": text}
        result = await self._post(cfg, "/embeddings", body)
        return [float(value) for value in result["data"][0]["embedding"]]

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
                event = json.loads(data)
                if "error" in event:
                    raise RuntimeError("Provider reported a streaming error")
                choices = event.get("choices")
                if choices:
                    content = (choices[0].get("delta") or {}).get("content")
                    if content:
                        yield content
