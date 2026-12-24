"""Shared data contracts and presets for CineCompanion MCP external tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

MCP_TRANSPORTS = ("stdio", "streamable_http")


def mask_secret_value(value: str) -> str:
    if not value:
        return ""
    return f"****{value[-4:]}" if len(value) >= 4 else "****"


def mask_secret_mapping(mapping: dict[str, str]) -> dict[str, str]:
    return {k: mask_secret_value(v) for k, v in mapping.items()}


class McpConnectionError(RuntimeError):
    """Sanitized, user-actionable failure when connecting to or invoking an MCP server."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class McpServerConfig:
    id: str
    name: str
    transport: str
    enabled: bool = True
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict, repr=False)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    timeout_seconds: float = 20.0
    allowed_tools: tuple[str, ...] = ()
    description: str = ""

    def redacted(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "command": self.command,
            "args": list(self.args),
            "env_keys": sorted(self.env.keys()),
            "env_masked": mask_secret_mapping(self.env),
            "url": self.url,
            "header_keys": sorted(self.headers.keys()),
            "headers_masked": mask_secret_mapping(self.headers),
            "timeout_seconds": self.timeout_seconds,
            "allowed_tools": list(self.allowed_tools),
            "description": self.description,
        }


@dataclass(frozen=True)
class McpToolSpec:
    qualified_name: str
    name: str
    server_id: str
    server_name: str
    description: str = ""
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}},
    )
    is_builtin: bool = False

    def to_openai_tool(self) -> dict[str, Any]:
        schema = self.input_schema if isinstance(self.input_schema, dict) else {}
        if schema.get("type") != "object":
            schema = {"type": "object", "properties": {}}
        return {
            "type": "function",
            "function": {
                "name": self.qualified_name,
                "description": (self.description or f"Tool {self.name} from {self.server_name}")[:512],
                "parameters": schema,
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "qualified_name": self.qualified_name,
            "name": self.name,
            "server_id": self.server_id,
            "server_name": self.server_name,
            "description": self.description,
            "input_schema": self.input_schema,
            "is_builtin": self.is_builtin,
        }


@dataclass(frozen=True)
class McpToolResult:
    ok: bool
    text: str
    is_error: bool = False
    truncated: bool = False
    duration_ms: int = 0
    server_name: str = ""
    tool_name: str = ""


class ToolManagerProtocol(Protocol):
    """Interface consumed by ChatOrchestrator for built-in and MCP tools."""

    async def list_available_tools(self, *, force_refresh: bool = False) -> tuple[list[McpToolSpec], list[dict[str, str]]]: ...

    async def execute_tool(
        self,
        qualified_name: str,
        arguments: dict[str, Any],
    ) -> McpToolResult: ...


MCP_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "dsh-free-search",
        "name": "DSH 免费联网搜索",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "-p", "dsh-free-search", "dsh-free-search-mcp"],
        "url": "",
        "timeout_seconds": 30.0,
        "allowed_tools": ["web_search", "web_fetch", "video_search"],
        "description": "免 API Key 多引擎联网搜索（含网页搜索、页面读取与视频检索），需本机已安装 Node.js / npx。",
        "docs_url": "https://github.com/DDDMUC/dsh-free-search",
    },
    {
        "id": "custom-http-mcp",
        "name": "远程 HTTP MCP 服务",
        "transport": "streamable_http",
        "command": "",
        "args": [],
        "url": "http://127.0.0.1:8080/mcp",
        "timeout_seconds": 20.0,
        "allowed_tools": [],
        "description": "连接任意支持标准 Streamable HTTP MCP 协议的本地或内网工具服务（如 SearXNG / 媒体库 MCP）。",
        "docs_url": "",
    },
)
