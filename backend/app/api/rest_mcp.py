"""MCP settings API; body validation never echoes environment or header secrets."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.mcp.client import redact_text
from app.mcp.models import MCP_PRESETS, McpConnectionError
from app.mcp.store import build_config

router = APIRouter(prefix="/api/v1")
_FIELDS = {
    "id", "name", "transport", "enabled", "command", "args", "env", "url", "headers",
    "timeout_seconds", "allowed_tools", "description", "clear_env", "clear_headers",
    "remove_env_keys", "remove_header_keys",
}


async def _payload(request: Request, *, draft: bool = False) -> dict:
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(422, "MCP 配置必须是有效的 JSON 对象。") from None
    allowed = _FIELDS | {"server_id"} if draft else _FIELDS
    if not isinstance(data, dict) or data.keys() - allowed:
        raise HTTPException(422, "MCP 配置格式不正确，请检查字段名称和参数。")
    return data


@router.get("/mcp/presets")
def list_presets() -> dict:
    return {"presets": list(MCP_PRESETS)}


@router.get("/mcp/servers")
async def list_servers(request: Request) -> dict:
    servers = await run_in_threadpool(request.app.state.mcp_store.list_servers)
    return {"servers": [server.redacted() for server in servers],
            "builtin_tools": [tool.to_dict() for tool in request.app.state.mcp_manager.list_builtin_tools()]}


@router.post("/mcp/servers", status_code=201)
async def create_server(request: Request) -> dict:
    data = await _payload(request)
    try:
        config = await run_in_threadpool(request.app.state.mcp_store.create, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    request.app.state.mcp_manager.invalidate_cache()
    return config.redacted()


@router.put("/mcp/servers/{server_id}")
async def update_server(server_id: str, request: Request) -> dict:
    data = await _payload(request)
    try:
        config = await run_in_threadpool(request.app.state.mcp_store.update, server_id, data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if config is None:
        raise HTTPException(404, "未找到该 MCP 服务。")
    request.app.state.mcp_manager.invalidate_cache()
    return config.redacted()


@router.delete("/mcp/servers/{server_id}")
async def delete_server(server_id: str, request: Request) -> dict:
    if not await run_in_threadpool(request.app.state.mcp_store.delete, server_id):
        raise HTTPException(404, "未找到该 MCP 服务。")
    request.app.state.mcp_manager.invalidate_cache()
    return {"deleted": True, "id": server_id}


@router.post("/mcp/servers/test")
async def test_server(request: Request) -> dict:
    data = await _payload(request, draft=True)
    stored_id = data.pop("server_id", None)
    current = None
    if stored_id is not None:
        if not isinstance(stored_id, str):
            raise HTTPException(422, "要复用的服务 ID 必须是字符串。")
        current = await run_in_threadpool(request.app.state.mcp_store.get, stored_id)
        if current is None:
            raise HTTPException(404, "未找到要测试的 MCP 服务。")
    try:
        candidate = build_config(data, current)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    try:
        return await request.app.state.mcp_manager.test_server(candidate)
    except McpConnectionError as exc:
        raise HTTPException(exc.status_code, redact_text(exc.detail, candidate)) from None


@router.get("/mcp/tools")
async def list_tools(request: Request) -> dict:
    value = request.query_params.get("refresh", "false").lower()
    if value not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
        raise HTTPException(422, "刷新参数必须为 true 或 false。")
    tools, errors = await request.app.state.mcp_manager.list_available_tools(
        force_refresh=value in {"true", "1", "yes", "on"},
    )
    return {"tools": [tool.to_dict() for tool in tools], "errors": errors}
