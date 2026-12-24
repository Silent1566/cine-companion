import asyncio
import ipaddress
import json
import math
import re
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, nullcontext
from urllib.parse import urlsplit

import httpx

from app.llm.router import (
    LLMClient,
    ModelRouter,
    SlotConfig,
    SlotNotConfigured,
    ToolCall,
    ToolCallingUnsupported,
    ToolTurnResponse,
)

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_CHAT_COMPLETIONS_SUFFIX = "/chat/completions"
_PROBE_TIMEOUT_SECONDS = 15.0
_PROBE_MESSAGES = [{"role": "user", "content": "hi"}]


class GatewayTestError(RuntimeError):
    """Sanitized, user-actionable failure when probing a candidate chat gateway."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def normalize_openai_base_url(value: str) -> str:
    """Validate and normalize an OpenAI-compatible base URL.

    Supports bare http[s]://host[:port] (appends /v1), existing /v1, trailing slashes,
    full /chat/completions endpoints (strips the suffix; appends /v1 if path becomes empty),
    and custom path prefixes (preserved without appending /v1).
    Rejects embedded credentials, query strings, fragments, and invalid hosts/ports.
    """
    raw = value.strip()
    if not raw:
        raise ValueError("请填写模型网关地址。")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise ValueError("模型网关地址格式不正确，不能包含空格或控制字符。")
    if "?" in raw or "#" in raw:
        raise ValueError("模型网关地址不能包含查询参数或片段（? / #）。")
    if "\\" in raw:
        raise ValueError("模型网关地址格式不正确，请填写有效的 http:// 或 https:// 地址。")

    try:
        parsed = urlsplit(raw)
    except ValueError:
        raise ValueError("模型网关地址格式不正确，请填写有效的 http:// 或 https:// 地址。") from None

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not raw.lower().startswith(f"{scheme}://"):
        raise ValueError("模型网关地址仅支持 http:// 或 https:// 协议。")
    if not parsed.netloc:
        raise ValueError("模型网关地址缺少主机名，请填写有效的 http:// 或 https:// 地址。")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("模型网关地址不能包含认证信息（用户名或密码）。")
    if parsed.query or parsed.fragment:
        raise ValueError("模型网关地址不能包含查询参数或片段（? / #）。")

    hostname = parsed.hostname
    if not hostname or parsed.netloc.endswith(":"):
        raise ValueError("模型网关地址主机名或端口格式不正确。")

    try:
        port = parsed.port
    except ValueError:
        raise ValueError("模型网关地址端口超出有效范围（1-65535）。") from None
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("模型网关地址端口超出有效范围（1-65535）。")

    if ":" in hostname:
        try:
            host_part = f"[{ipaddress.IPv6Address(hostname).compressed}]"
        except ValueError:
            raise ValueError("模型网关地址主机名格式不正确。") from None
    else:
        try:
            host_part = str(ipaddress.IPv4Address(hostname))
        except ValueError:
            try:
                ascii_host = hostname.encode("idna").decode("ascii").lower()
            except UnicodeError:
                raise ValueError("模型网关地址主机名格式不正确。") from None
            labels = ascii_host.split(".")
            if len(ascii_host) > 253 or any(not _HOST_LABEL_RE.match(label) for label in labels):
                raise ValueError("模型网关地址主机名格式不正确。")
            host_part = ascii_host

    default_port = 443 if scheme == "https" else 80
    netloc = host_part if (port is None or port == default_port) else f"{host_part}:{port}"

    path = parsed.path.rstrip("/")
    if path.lower().endswith(_CHAT_COMPLETIONS_SUFFIX):
        path = path[: -len(_CHAT_COMPLETIONS_SUFFIX)].rstrip("/")
    if not path:
        path = "/v1"

    normalized = f"{scheme}://{netloc}{path}"
    try:
        httpx.URL(normalized)
    except httpx.InvalidURL:
        raise ValueError("模型网关地址格式不正确，请填写有效的 http:// 或 https:// 地址。") from None
    return normalized


class OpenAICompatClient(LLMClient):
    """OpenAI/Ollama text and embeddings; injected HTTP clients remain caller-owned."""

    def __init__(self, router: ModelRouter, http_client: httpx.AsyncClient | None = None) -> None:
        self.router = router
        self.http_client = http_client

    def _http(
        self,
        *,
        timeout: float = 60.0,
        follow_redirects: bool = False,
    ) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        if self.http_client is not None:
            return nullcontext(self.http_client)  # The caller owns the injected client.
        return httpx.AsyncClient(timeout=timeout, follow_redirects=follow_redirects)

    @staticmethod
    def _headers(cfg: SlotConfig) -> dict[str, str]:
        return {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}

    @staticmethod
    def _endpoint(cfg: SlotConfig, path: str) -> str:
        base = normalize_openai_base_url(cfg.base_url) if cfg.base_url.strip() else ""
        return base + path

    async def _post(self, cfg: SlotConfig, path: str, body: dict) -> object:
        async with self._http() as client:
            response = await client.post(
                self._endpoint(cfg, path), headers=self._headers(cfg), json=body,
            )
            response.raise_for_status()
            try:
                result = response.json()
            except (ValueError, TypeError) as exc:
                raise RuntimeError("Provider returned malformed JSON payload") from exc
            return result

    async def test_chat_connection(
        self,
        cfg: SlotConfig,
        *,
        timeout: float = _PROBE_TIMEOUT_SECONDS,
    ) -> str:
        """Probe a candidate chat gateway with one tiny, privacy-free turn without saving."""
        url = normalize_openai_base_url(cfg.base_url) + _CHAT_COMPLETIONS_SUFFIX
        body = {
            "model": cfg.model,
            "messages": _PROBE_MESSAGES,
            "max_tokens": 8,
            "stream": False,
        }
        try:
            async with asyncio.timeout(timeout), self._http(timeout=timeout, follow_redirects=False) as client:
                response = await client.post(
                    url,
                    headers=self._headers(cfg),
                    json=body,
                    timeout=timeout,
                    follow_redirects=False,
                )
        except (httpx.TimeoutException, TimeoutError):
            raise GatewayTestError(
                504,
                "连接模型网关超时，请检查网络连接、服务状态或网关地址是否正确。",
            ) from None
        except httpx.ConnectError:
            raise GatewayTestError(
                502,
                "无法连接到模型网关，请检查地址、端口及本地或远程服务是否已启动。",
            ) from None
        except (httpx.HTTPError, UnicodeEncodeError):
            raise GatewayTestError(
                502,
                "连接模型网关失败，请检查网关地址、网络连通性及密钥格式。",
            ) from None

        status = response.status_code
        if 300 <= status < 400:
            raise GatewayTestError(
                502,
                "模型网关返回了重定向，请直接填写最终的模型接口地址（如 http://host:port/v1），不要使用会跳转的地址。",
            )
        if status in (401, 403):
            raise GatewayTestError(
                502,
                "模型网关鉴权失败，请检查模型密钥（API Key）是否正确且具备该模型权限。",
            )
        if status in (400, 422):
            raise GatewayTestError(
                502,
                "模型网关拒绝了测试请求，请检查模型名称是否正确，或确认网关兼容 OpenAI 对话接口。",
            )
        if status in (404, 405):
            raise GatewayTestError(
                502,
                "未找到对话接口路径（/chat/completions），请检查模型网关地址路径或模型名称是否正确。",
            )
        if status == 429:
            raise GatewayTestError(
                502,
                "模型网关触发限流或配额不足，请稍后重试或检查账号额度。",
            )
        if status >= 500:
            raise GatewayTestError(
                502,
                "模型网关服务暂时异常，请稍后重试或检查上游网关状态。",
            )
        if status < 200 or status >= 300:
            raise GatewayTestError(
                502,
                "模型网关返回异常状态，请检查网关地址、模型名称和密钥配置。",
            )

        try:
            payload = response.json()
        except (ValueError, TypeError):
            raise GatewayTestError(
                502,
                "模型网关返回的不是有效 JSON 响应，请确认填写的是 OpenAI 兼容接口地址而非网页地址。",
            ) from None

        if not isinstance(payload, dict) or payload.get("error") is not None:
            raise GatewayTestError(
                502,
                "模型网关未返回有效的对话结果，请检查模型名称、密钥权限或接口兼容性。",
            )

        choices = payload.get("choices")
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise GatewayTestError(
                502,
                "模型网关返回的响应缺少有效对话内容，请检查接口路径和模型是否支持 OpenAI 对话格式。",
            )
        return cfg.model

    async def complete(self, slot: str, messages: list[dict], json_mode: bool = False) -> str:
        cfg = self.router.get_slot(slot)
        body = {**cfg.options, "model": cfg.model, "messages": messages, "stream": False}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        result = await self._post(cfg, _CHAT_COMPLETIONS_SUFFIX, body)
        choices = result.get("choices") if isinstance(result, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise RuntimeError("Provider returned malformed completion payload")
        return content

    async def complete_with_tools(
        self,
        slot: str,
        messages: list[dict],
        tools: list[dict],
        *,
        tool_choice: str = "auto",
    ) -> ToolTurnResponse:
        cfg = self.router.get_slot(slot)
        body = {
            **cfg.options,
            "model": cfg.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "stream": False,
        }
        async with self._http() as client:
            response = await client.post(
                self._endpoint(cfg, _CHAT_COMPLETIONS_SUFFIX),
                headers=self._headers(cfg),
                json=body,
            )
        if response.status_code in (400, 404, 422, 501):
            raise ToolCallingUnsupported(f"Provider returned HTTP {response.status_code} for tool calling")
        response.raise_for_status()
        try:
            result = response.json()
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Provider returned malformed JSON payload") from exc
        if isinstance(result, dict) and result.get("error") is not None:
            raise ToolCallingUnsupported("Provider reported an error for tool calling")
        choices = result.get("choices") if isinstance(result, dict) else None
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            raise RuntimeError("Provider returned malformed completion payload")
        raw_content = message.get("content")
        content = raw_content if isinstance(raw_content, str) else ""
        raw_calls = message.get("tool_calls")
        parsed_calls: list[ToolCall] = []
        if isinstance(raw_calls, list):
            for idx, item in enumerate(raw_calls):
                if not isinstance(item, dict):
                    continue
                fn = item.get("function")
                if not isinstance(fn, dict):
                    continue
                name = fn.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                raw_args = fn.get("arguments", "{}")
                if isinstance(raw_args, dict):
                    args = raw_args
                elif isinstance(raw_args, str):
                    try:
                        decoded = json.loads(raw_args) if raw_args.strip() else {}
                        args = decoded if isinstance(decoded, dict) else {}
                    except (ValueError, TypeError):
                        args = {}
                else:
                    args = {}
                call_id = item.get("id")
                call_id_str = call_id if isinstance(call_id, str) and call_id.strip() else f"call_{idx}"
                parsed_calls.append(ToolCall(id=call_id_str, name=name.strip(), arguments=args))
        if not parsed_calls and not content:
            raise ToolCallingUnsupported("Provider returned neither content nor tool calls")
        return ToolTurnResponse(content=content, tool_calls=tuple(parsed_calls))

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
            "POST", self._endpoint(cfg, _CHAT_COMPLETIONS_SUFFIX),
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
