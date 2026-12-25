"""Unified built-in catalog and independently failing external MCP tools."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from dataclasses import replace
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool

from app.mcp.client import StdioMcpClient, StreamableHttpMcpClient, redact_text
from app.mcp.models import McpConnectionError, McpServerConfig, McpToolResult, McpToolSpec
from app.mcp.store import McpServerStore


def _client(cfg: McpServerConfig):
    return StdioMcpClient(cfg) if cfg.transport == "stdio" else StreamableHttpMcpClient(cfg)


def _qualified_name(server_id: str, tool_name: str, *, hashed: bool = False) -> str:
    safe_server = re.sub(r"[^a-zA-Z0-9_-]", "_", server_id)
    safe_tool = re.sub(r"[^a-zA-Z0-9_-]", "_", tool_name)
    name = f"mcp__{safe_server}__{safe_tool}"
    if hashed or len(name) > 64 or safe_tool != tool_name or "__" in server_id or "__" in tool_name:
        digest = hashlib.sha256(f"{server_id}\0{tool_name}".encode("utf-8")).hexdigest()[:10]
        name = f"{name[:53]}_{digest}"
    return name


def _tool_specs(cfg: McpServerConfig, raw_tools: list[dict]) -> list[McpToolSpec]:
    if not isinstance(raw_tools, list):
        raise McpConnectionError(502, "MCP 服务没有返回有效的工具列表。")
    specs: list[McpToolSpec] = []
    seen: set[str] = set()
    for raw in raw_tools:
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"]:
            raise McpConnectionError(502, "MCP 服务返回了无效的工具说明。")
        name = raw["name"]
        if name in seen or (cfg.allowed_tools and name not in cfg.allowed_tools):
            continue
        seen.add(name)
        schema = raw.get("inputSchema", {"type": "object", "properties": {}})
        description = raw.get("description", "")
        specs.append(McpToolSpec(
            qualified_name=_qualified_name(cfg.id, name), name=name, server_id=cfg.id, server_name=cfg.name,
            description=redact_text(description, cfg) if isinstance(description, str) else "",
            input_schema=schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
        ))
    return specs


class McpToolManager:
    def __init__(
        self, store: McpServerStore, cine_catalog=None, client_factory: Callable | None = None,
        cache_ttl_seconds: float = 60.0, plugin_manager=None,
    ) -> None:
        self.store = store
        self.cine_catalog = cine_catalog
        self.client_factory = client_factory or _client
        self.cache_ttl_seconds = cache_ttl_seconds
        self.plugin_manager = plugin_manager
        self._cached_at: float | None = None
        self._cached_tools: list[McpToolSpec] = []
        self._cached_errors: list[dict[str, str]] = []
        self._routes: dict[str, tuple[str, str]] = {}
        self._refresh_lock = asyncio.Lock()
        self._generation = 0

    def list_builtin_tools(self) -> list[McpToolSpec]:
        if self.cine_catalog is None:
            return []
        return [McpToolSpec(
            qualified_name="builtin__search_media", name="search_media", server_id="builtin",
            server_name="影视片库", description="搜索影视片库，获取电影或剧集的名称、年份、简介与评分。",
            input_schema={
                "type": "object", "properties": {
                    "query": {"type": "string", "description": "影视名称或关键词"},
                    "media_type": {"type": "string", "enum": ["movie", "tv"]},
                }, "required": ["query"],
            }, is_builtin=True,
        )]

    def invalidate_cache(self) -> None:
        self._cached_at = None
        self._routes = {}
        self._generation += 1

    def _cache_valid(self) -> bool:
        return self._cached_at is not None and time.monotonic() - self._cached_at < self.cache_ttl_seconds

    async def _discover(self, cfg: McpServerConfig) -> tuple[list[McpToolSpec], dict[str, str] | None]:
        try:
            return _tool_specs(cfg, await self.client_factory(cfg).list_tools()), None
        except McpConnectionError as exc:
            detail = redact_text(exc.detail, cfg)
        except Exception:
            detail = "读取 MCP 工具失败，请检查服务配置和运行状态。"
        return [], {"server_id": cfg.id, "server_name": cfg.name, "error": detail}

    async def list_available_tools(self, *, force_refresh: bool = False) -> tuple[list[McpToolSpec], list[dict[str, str]]]:
        if force_refresh or not self._cache_valid():
            async with self._refresh_lock:
                if force_refresh or not self._cache_valid():
                    generation = self._generation
                    configs = await run_in_threadpool(self.store.list_servers)
                    batches = await asyncio.gather(*(self._discover(cfg) for cfg in configs if cfg.enabled))
                    tools: list[McpToolSpec] = []
                    errors: list[dict[str, str]] = []
                    routes: dict[str, tuple[str, str]] = {}
                    for specs, error in batches:
                        if error is not None:
                            errors.append(error)
                        for spec in specs:
                            route = (spec.server_id, spec.name)
                            if spec.qualified_name in routes and routes[spec.qualified_name] != route:
                                spec = replace(spec, qualified_name=_qualified_name(*route, hashed=True))
                            routes[spec.qualified_name] = route
                            tools.append(spec)
                    self._cached_tools, self._cached_errors, self._routes = tools, errors, routes
                    # An invalidation during discovery must not leave a fresh-looking stale cache.
                    self._cached_at = time.monotonic() if generation == self._generation else None
        plugin_tools = self.plugin_manager.list_tool_specs() if self.plugin_manager is not None else []
        return self.list_builtin_tools() + plugin_tools + list(self._cached_tools), [dict(error) for error in self._cached_errors]

    async def test_server(self, cfg: McpServerConfig) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            specs = _tool_specs(cfg, await self.client_factory(cfg).list_tools())
        except McpConnectionError as exc:
            raise McpConnectionError(exc.status_code, redact_text(exc.detail, cfg)) from None
        except Exception:
            raise McpConnectionError(502, "连接 MCP 服务失败，请检查启动命令、地址、认证配置和运行状态。") from None
        return {"ok": True, "server_name": cfg.name, "latency_ms": int((time.perf_counter() - started) * 1000),
                "tools": [spec.to_dict() for spec in specs]}

    async def _search_media(self, arguments: dict[str, Any]) -> str:
        query = arguments.get("query")
        media_type = arguments.get("media_type")
        if not isinstance(query, str) or not query.strip() or media_type not in (None, "movie", "tv"):
            raise ValueError("请提供非空的搜索关键词，类型仅支持 movie 或 tv。")
        items = await self.cine_catalog.search(query.strip(), media_type)
        if not items:
            return "影视片库没有找到匹配结果。"
        lines = []
        for item in items[:5]:
            kind = "电影" if item.get("media_type") == "movie" else "剧集"
            line = f"{item.get('title') or '未知标题'}（{item.get('year') or '年份未知'}，{kind}）"
            if item.get("overview"):
                line += "\n简介：" + str(item["overview"])[:400]
            ratings = item.get("external_ratings") or item.get("ratings") or {}
            if isinstance(ratings, dict) and ratings:
                line += "\n评分：" + "，".join(f"{source} {rating}" for source, rating in ratings.items())
            lines.append(line)
        return "\n\n".join(lines)

    async def execute_tool(self, qualified_name: str, arguments: dict[str, Any]) -> McpToolResult:
        started = time.perf_counter()
        cfg: McpServerConfig | None = None
        server_name, tool_name = "", qualified_name
        try:
            if not isinstance(arguments, dict):
                raise ValueError("工具参数必须是 JSON 对象。")
            if qualified_name == "builtin__search_media" and self.cine_catalog is not None:
                server_name, tool_name = "影视片库", "search_media"
                text = await self._search_media(arguments)
                return McpToolResult(True, text[:12000], truncated=len(text) > 12000,
                                     duration_ms=int((time.perf_counter() - started) * 1000),
                                     server_name=server_name, tool_name=tool_name)
            if qualified_name.startswith("plugin__") and self.plugin_manager is not None:
                return await self.plugin_manager.execute_tool(qualified_name, arguments)
            await self.list_available_tools()
            route = self._routes.get(qualified_name)
            if route is None:
                raise ValueError("该工具不可用，请刷新工具列表。")
            server_id, tool_name = route
            cfg = await run_in_threadpool(self.store.get, server_id)
            if cfg is None or not cfg.enabled or (cfg.allowed_tools and tool_name not in cfg.allowed_tools):
                raise ValueError("该 MCP 服务已关闭或工具不在允许列表中。")
            server_name = cfg.name
            result = await self.client_factory(cfg).call_tool(tool_name, arguments)
            text = redact_text(result.text, cfg)
            return replace(result, text=text[:12000], truncated=result.truncated or len(text) > 12000,
                           server_name=server_name, tool_name=tool_name,
                           duration_ms=int((time.perf_counter() - started) * 1000))
        except McpConnectionError as exc:
            detail = redact_text(exc.detail, cfg) if cfg else "工具连接失败，请检查服务配置。"
        except ValueError:
            # Validation branches use fixed messages; unexpected provider errors do not.
            detail = "工具不可用或参数不正确，请检查关键词、工具列表及服务配置。"
        except Exception:
            detail = "工具执行失败，请检查服务状态或稍后重试。"
        return McpToolResult(False, detail, is_error=True, duration_ms=int((time.perf_counter() - started) * 1000),
                             server_name=server_name, tool_name=tool_name)
