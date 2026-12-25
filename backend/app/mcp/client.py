"""Small MCP JSON-RPC clients using only the standard library and existing httpx."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Any

import httpx

from app.mcp.models import McpConnectionError, McpServerConfig, McpToolResult

_PROTOCOL_VERSION = "2025-03-26"
_MAX_FRAME_BYTES = 4 * 1024 * 1024
_MAX_TEXT = 12000


def _protocol_error() -> McpConnectionError:
    return McpConnectionError(502, "MCP 服务返回了无效的协议响应，请检查工具名称、参数和服务版本。")


def _build_stdio_env(command: str, user_env: dict[str, str]) -> dict[str, str]:
    """Build subprocess env with writable npm cache and peer-dep compat for npx/npm."""
    env = {**os.environ, **user_env}
    stem = Path(command).stem.lower()
    if stem in ("npx", "npm"):
        user_keys = {k.lower() for k in user_env}
        base = Path(os.environ.get("CINE_DATA_DIR") or Path.cwd() / "data") / "mcp-cache"
        npm_cache = base / "npm"
        tmp_dir = base / "tmp"
        try:
            npm_cache.mkdir(parents=True, exist_ok=True)
            tmp_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            fallback = Path(tempfile.gettempdir()) / "cine-mcp-cache"
            npm_cache = fallback / "npm"
            tmp_dir = fallback / "tmp"
            npm_cache.mkdir(parents=True, exist_ok=True)
            tmp_dir.mkdir(parents=True, exist_ok=True)
        if "npm_config_cache" not in user_keys:
            env["npm_config_cache"] = str(npm_cache)
            env["NPM_CONFIG_CACHE"] = str(npm_cache)
        if "npm_config_legacy_peer_deps" not in user_keys:
            env["npm_config_legacy_peer_deps"] = "true"
            env["NPM_CONFIG_LEGACY_PEER_DEPS"] = "true"
        if "temp" not in user_keys:
            env["TEMP"] = str(tmp_dir)
        if "tmp" not in user_keys:
            env["TMP"] = str(tmp_dir)
    return env


def _resolve_stdio_executable(command: str, args: tuple[str, ...] | list[str]) -> tuple[str, list[str]]:
    """Resolve direct executables and Windows shims without building a shell string."""
    executable = shutil.which(command)
    if not executable:
        raise McpConnectionError(502, "找不到 MCP 启动命令，请检查是否已安装对应程序（例如 Python 或 Node.js）。")
    argv = list(args)
    path = Path(executable)
    if sys.platform != "win32" or path.suffix.lower() not in (".cmd", ".bat"):
        return executable, argv
    # npm ships these JS entry points alongside its Windows batch wrappers.
    entry = {"npx": "npx-cli.js", "npm": "npm-cli.js"}.get(path.stem.lower())
    node = str(path.parent / "node.exe") if (path.parent / "node.exe").is_file() else shutil.which("node")
    if entry and node:
        cli = path.parent / "node_modules" / "npm" / "bin" / entry
        if cli.is_file():
            return node, [str(cli), *argv]
    # cmd.exe still interprets metacharacters even with a list of arguments.
    # Refuse ambiguous arguments rather than execute injected shell syntax.
    if any(any(c in value for c in '&|<>^()%!"\r\n') for value in [executable, *argv]):
        raise McpConnectionError(422, "Windows 批处理启动参数不能包含命令控制字符，请使用直接可执行程序或 Node.js 入口脚本。")
    cmd = shutil.which("cmd.exe")
    if not cmd:
        raise McpConnectionError(502, "找不到 Windows 命令解释器，无法启动该 MCP 批处理程序。")
    # CALL handles a quoted batch path containing spaces; each argument stays separate.
    return cmd, ["/d", "/c", "call", executable, *argv]


def redact_text(text: str, cfg: McpServerConfig) -> str:
    """Do not let a remote error echo configured environment/header credentials."""
    secrets = set(cfg.env.values()) | set(cfg.headers.values())
    for value in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(value, "[已隐藏]")
    return text


def _tool_result(result: dict, cfg: McpServerConfig, name: str, duration_ms: int) -> McpToolResult:
    content = result.get("content", [])
    if not isinstance(content, list):
        raise _protocol_error()
    texts: list[str] = []
    for block in content:
        if not isinstance(block, dict):
            raise _protocol_error()
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            texts.append(block["text"])
        else:
            # Summarize binary blocks instead of exposing unbounded base64 blobs.
            summary = {k: v for k, v in block.items() if k not in ("data", "blob")}
            if isinstance(summary.get("resource"), dict):
                summary["resource"] = {k: v for k, v in summary["resource"].items() if k not in ("blob", "data")}
            texts.append(json.dumps(summary, ensure_ascii=False))
    if not texts and isinstance(result.get("structuredContent"), dict):
        texts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    is_error = bool(result.get("isError", False))
    text = redact_text("\n".join(texts), cfg)
    if not text:
        text = "工具报告错误，未返回错误详情。" if is_error else "工具执行完成，未返回文本内容。"
    return McpToolResult(
        ok=not is_error, text=text[:_MAX_TEXT], is_error=is_error, truncated=len(text) > _MAX_TEXT,
        duration_ms=duration_ms, server_name=cfg.name, tool_name=name,
    )


class _RpcSession:
    def __init__(self) -> None:
        self.next_id = 0

    async def exchange(self, message: dict) -> dict | None:
        raise NotImplementedError

    async def request(self, method: str, params: dict | None = None, *, notification: bool = False) -> dict:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if not notification:
            self.next_id += 1
            message["id"] = self.next_id
        response = await self.exchange(message)
        if notification:
            return {}
        if (not isinstance(response, dict) or response.get("jsonrpc") != "2.0"
                or type(response.get("id")) is not int or response["id"] != message["id"] or "error" in response
                or not isinstance(response.get("result"), dict)):
            raise _protocol_error()
        return response["result"]

    async def initialize(self) -> None:
        result = await self.request("initialize", {
            "protocolVersion": _PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "cine-companion", "version": "0.1.0"},
        })
        if result.get("protocolVersion") != _PROTOCOL_VERSION:
            raise McpConnectionError(502, "MCP 服务不支持所需的协议版本（2025-03-26），请更新服务。")
        await self.request("notifications/initialized", notification=True)

    async def list_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            result = await self.request("tools/list", {"cursor": cursor} if cursor is not None else {})
            page = result.get("tools")
            if not isinstance(page, list) or not all(isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"] for t in page):
                raise _protocol_error()
            tools.extend(page)
            cursor = result.get("nextCursor")
            if cursor is None or cursor == "":
                return tools
            if not isinstance(cursor, str) or cursor in seen:
                raise _protocol_error()
            seen.add(cursor)


class _StdioSession(_RpcSession):
    def __init__(self, process: asyncio.subprocess.Process) -> None:
        super().__init__()
        self.process = process

    async def _write(self, message: dict) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.process.stdin.drain()

    async def exchange(self, message: dict) -> dict | None:
        await self._write(message)
        if "id" not in message:
            return None
        assert self.process.stdout is not None
        while True:
            line = await self.process.stdout.readline()
            if not line:
                raise McpConnectionError(502, "MCP 程序已退出或关闭输出，请检查启动命令及参数。")
            try:
                response = json.loads(line)
            except (ValueError, UnicodeError):
                continue  # Some programs print a startup banner before JSON-RPC frames.
            if not isinstance(response, dict) or response.get("jsonrpc") != "2.0":
                continue
            if "method" in response:
                if "id" in response:
                    reply = {"jsonrpc": "2.0", "id": response["id"]}
                    if response["method"] == "ping":
                        reply["result"] = {}
                    else:
                        reply["error"] = {"code": -32601, "message": "Client method not supported"}
                    await self._write(reply)
                continue
            if response.get("id") == message["id"]:
                return response


def _check_http_status(status: int) -> None:
    if 300 <= status < 400:
        detail = "MCP 地址返回了重定向，请直接填写最终接口地址，不会向跳转地址转发认证信息。"
    elif status in (401, 403):
        detail = "MCP 服务鉴权失败，请检查请求头中的密钥及访问权限。"
    elif status in (404, 405):
        detail = "未找到 MCP 接口路径，请检查地址是否为流式 HTTP MCP 端点。"
    elif status == 429:
        detail = "MCP 服务触发限流或配额不足，请稍后重试。"
    elif status >= 500:
        detail = "MCP 服务暂时异常，请检查服务状态或稍后重试。"
    elif status < 200 or status >= 300:
        detail = "MCP 服务拒绝了请求，请检查接口地址及协议兼容性。"
    else:
        return
    raise McpConnectionError(502, detail)


class _HttpSession(_RpcSession):
    def __init__(self, cfg: McpServerConfig, client: httpx.AsyncClient) -> None:
        super().__init__()
        self.cfg = cfg
        self.client = client
        self.session_id: str | None = None

    async def exchange(self, message: dict) -> dict | None:
        headers = httpx.Headers(self.cfg.headers)
        headers.update({"Accept": "application/json, text/event-stream", "Content-Type": "application/json"})
        if self.session_id is not None:
            headers["Mcp-Session-Id"] = self.session_id
        headers["MCP-Protocol-Version"] = _PROTOCOL_VERSION
        async with self.client.stream(
            "POST", self.cfg.url, headers=headers, json=message,
            timeout=self.cfg.timeout_seconds, follow_redirects=False,
        ) as response:
            _check_http_status(response.status_code)
            returned_session = response.headers.get("Mcp-Session-Id")
            if returned_session is not None:
                self.session_id = returned_session
            if "id" not in message:
                return None
            if "text/event-stream" not in response.headers.get("content-type", "").lower():
                data = await response.aread()
                if len(data) > _MAX_FRAME_BYTES:
                    raise _protocol_error()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise _protocol_error()
                return payload
            data_lines: list[str] = []
            data_size = 0
            async for line in response.aiter_lines():
                if line.startswith("data:"):
                    part = line[5:]
                    if part.startswith(" "):
                        part = part[1:]
                    data_size += len(part)
                    if data_size > _MAX_FRAME_BYTES:
                        raise _protocol_error()
                    data_lines.append(part)
                elif not line and data_lines:
                    payload = self._event(data_lines)
                    data_lines = []
                    data_size = 0
                    if isinstance(payload, dict) and payload.get("id") == message["id"]:
                        return payload
            if data_lines:
                payload = self._event(data_lines)
                if isinstance(payload, dict) and payload.get("id") == message["id"]:
                    return payload
            raise _protocol_error()

    @staticmethod
    def _event(data_lines: list[str]) -> object:
        data = "\n".join(data_lines)
        return None if data.strip() in ("", "[DONE]") else json.loads(data)


class _McpClient:
    def __init__(self, cfg: McpServerConfig) -> None:
        self.cfg = cfg

    @asynccontextmanager
    async def _connect(self):
        raise NotImplementedError
        yield  # pragma: no cover

    async def _run(self, method: str, arguments: dict | None = None) -> object:
        try:
            async with asyncio.timeout(self.cfg.timeout_seconds), self._connect() as session:
                await session.initialize()
                if method == "tools/list":
                    return await session.list_tools()
                return await session.request(method, arguments)
        except McpConnectionError:
            raise
        except (TimeoutError, httpx.TimeoutException):
            raise McpConnectionError(504, "连接 MCP 服务超时，请检查服务状态、网络连接或适当增加超时时间。") from None
        except httpx.ConnectError:
            raise McpConnectionError(502, "无法连接到 MCP 服务，请检查地址、端口及服务是否已启动。") from None
        except (ValueError, UnicodeError):
            raise _protocol_error() from None
        except Exception:
            # Never expose raw subprocess errors, HTTP bodies, URLs or secret values.
            raise McpConnectionError(502, "连接 MCP 服务失败，请检查启动命令、接口地址和认证配置。") from None

    async def list_tools(self) -> list[dict]:
        return await self._run("tools/list")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> McpToolResult:
        started = time.perf_counter()
        result = await self._run("tools/call", {"name": name, "arguments": arguments})
        return _tool_result(result, self.cfg, name, int((time.perf_counter() - started) * 1000))


class StdioMcpClient(_McpClient):
    @asynccontextmanager
    async def _connect(self):
        executable, args = _resolve_stdio_executable(self.cfg.command, self.cfg.args)
        env = _build_stdio_env(self.cfg.command, self.cfg.env)
        process = await asyncio.create_subprocess_exec(
            executable, *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env=env, limit=_MAX_FRAME_BYTES,
        )
        try:
            yield _StdioSession(process)
        finally:
            if process.stdin is not None:
                process.stdin.close()
            if process.returncode is None:
                try:
                    process.terminate()
                except ProcessLookupError:
                    pass
            try:
                await asyncio.wait_for(process.wait(), timeout=1.0)
            except TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()


class StreamableHttpMcpClient(_McpClient):
    def __init__(self, cfg: McpServerConfig, http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(cfg)
        self.http_client = http_client

    @asynccontextmanager
    async def _connect(self):
        context = nullcontext(self.http_client) if self.http_client is not None else httpx.AsyncClient(
            timeout=self.cfg.timeout_seconds, follow_redirects=False,
        )
        async with context as client:
            yield _HttpSession(self.cfg, client)
