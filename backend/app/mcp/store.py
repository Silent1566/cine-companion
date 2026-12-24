"""SQLite persistence and validation shared by MCP drafts and saved servers."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.db.database import Database
from app.mcp.models import MCP_TRANSPORTS, McpServerConfig


def _validate_url(url: str) -> None:
    if any(ch.isspace() or ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in url):
        raise ValueError("MCP 服务地址不能包含空格或控制字符。")
    if "#" in url or "\\" in url:
        raise ValueError("MCP 服务地址不能包含片段或反斜杠。")
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.port == 0 or parts.netloc.endswith(":"):
            raise ValueError
        httpx.URL(url)
    except (ValueError, httpx.InvalidURL):
        raise ValueError("请填写有效的 http:// 或 https:// MCP 服务地址。") from None
    if "@" in parts.netloc:
        raise ValueError("MCP 服务地址不能包含用户名或密码，请使用请求头配置认证信息。")


def _strings(values: object) -> tuple[str, ...]:
    if not isinstance(values, list) or not all(isinstance(s, str) and "\x00" not in s for s in values):
        raise ValueError("参数、工具名和要移除的键必须是字符串列表，不能包含空字符。")
    return tuple(values)


def _secrets(data: dict, key: str, current: dict[str, str]) -> dict[str, str]:
    updates = data.get(key, {})
    clear = data.get(f"clear_{key}", False)
    if not isinstance(updates, dict) or not isinstance(clear, bool):
        raise ValueError("环境变量或请求头配置格式不正确。")
    header = key == "headers"
    remove = _strings(data.get("remove_header_keys" if header else "remove_env_keys", []))
    for k, v in updates.items():
        if not isinstance(k, str) or not k or not isinstance(v, str) or "\x00" in k + v:
            raise ValueError("环境变量和请求头必须使用有效的字符串键值对。")
        if header:
            if not re.fullmatch(r"[a-zA-Z0-9!#$%&'*+.^_`|~-]+", k) or not v.isascii() or not v.isprintable():
                raise ValueError("请求头格式不正确，不能包含换行、控制字符或非 ASCII 字符。")
        elif "=" in k:
            raise ValueError("环境变量名不能包含等号。")
    # Header names are case-insensitive; never send duplicate authorization values.
    normalize = str.lower if header else str
    merged = {} if clear else {normalize(k): (k, v) for k, v in current.items()}
    for k in remove:
        merged.pop(normalize(k), None)
    merged.update({normalize(k): (k, v) for k, v in updates.items()})
    return dict(merged.values())


def build_config(data: dict, current: McpServerConfig | None = None) -> McpServerConfig:
    """Apply partial changes without writing secrets or a test draft to disk."""
    base = current or McpServerConfig(uuid4().hex, "", "")
    server_id = data.get("id", base.id)
    if not isinstance(server_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", server_id):
        raise ValueError("服务 ID 必须是 1 至 64 个英文字母、数字、下划线或连字符。")
    if current and server_id != current.id:
        raise ValueError("不能修改已有的服务 ID。")
    name = data.get("name", base.name)
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        raise ValueError("请填写服务名称，长度不能超过 120 个字符。")
    transport = data.get("transport", base.transport)
    if transport not in MCP_TRANSPORTS:
        raise ValueError("请选择标准输入输出或流式 HTTP 传输方式。")
    timeout = data.get("timeout_seconds", base.timeout_seconds)
    if not isinstance(timeout, (int, float)) or not 3 <= timeout <= 120:
        raise ValueError("超时时间必须在 3 至 120 秒之间。")
    enabled = data.get("enabled", base.enabled)
    description = data.get("description", base.description)
    command = data.get("command", base.command)
    url = data.get("url", base.url)
    if not isinstance(enabled, bool) or not all(isinstance(s, str) for s in (description, command, url)):
        raise ValueError("启用状态、描述、命令或地址的格式不正确。")
    if transport == "stdio" and (not command.strip() or any(c in command for c in "\r\n\x00")):
        raise ValueError("请填写启动命令，不能包含换行或空字符。")
    if transport == "streamable_http" or url:
        _validate_url(url)
    # A URL change starts a new credential scope, even for a partial replacement.
    changed_url = base.url != url
    if changed_url and base.headers and not data.get("headers") and data.get("clear_headers") is not True:
        raise ValueError("服务地址已更换，不会向新地址转发已保存的请求头，请重新填写或明确清空请求头。")
    return McpServerConfig(
        id=server_id, name=name.strip(), transport=transport, enabled=enabled,
        command=command.strip(), args=_strings(data.get("args", list(base.args))),
        env=_secrets(data, "env", base.env), url=url,
        headers=_secrets(data, "headers", {} if changed_url else base.headers),
        timeout_seconds=float(timeout), allowed_tools=_strings(data.get("allowed_tools", list(base.allowed_tools))),
        description=description,
    )


def _config(row: sqlite3.Row) -> McpServerConfig:
    return McpServerConfig(
        id=row["id"], name=row["name"], transport=row["transport"], enabled=bool(row["enabled"]),
        command=row["command"], args=tuple(json.loads(row["args_json"])), env=json.loads(row["env_json"]),
        url=row["url"], headers=json.loads(row["headers_json"]), timeout_seconds=row["timeout_seconds"],
        allowed_tools=tuple(json.loads(row["allowed_tools_json"])), description=row["description"],
    )


def _values(cfg: McpServerConfig) -> tuple:
    return (cfg.name, cfg.transport, cfg.enabled, cfg.command, json.dumps(cfg.args),
            json.dumps(cfg.env), cfg.url, json.dumps(cfg.headers), cfg.timeout_seconds,
            json.dumps(cfg.allowed_tools), cfg.description, cfg.id)


class McpServerStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_servers(self) -> list[McpServerConfig]:
        with closing(self.db.connect()) as conn:
            return [_config(row) for row in conn.execute("SELECT * FROM mcp_servers ORDER BY created_at, id")]

    def get(self, server_id: str) -> McpServerConfig | None:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM mcp_servers WHERE id=?", (server_id,)).fetchone()
            return _config(row) if row else None

    def create(self, data: dict) -> McpServerConfig:
        cfg = build_config(data)
        try:
            with closing(self.db.connect()) as conn, conn:
                conn.execute(
                    "INSERT INTO mcp_servers (name, transport, enabled, command, args_json, env_json, "
                    "url, headers_json, timeout_seconds, allowed_tools_json, description, id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", _values(cfg),
                )
        except sqlite3.IntegrityError:
            raise ValueError("该服务 ID 已存在，请更换。") from None
        return cfg

    def update(self, server_id: str, data: dict) -> McpServerConfig | None:
        with closing(self.db.connect()) as conn, conn:
            # Keep the read/merge/write atomic across concurrent settings changes.
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM mcp_servers WHERE id=?", (server_id,)).fetchone()
            if row is None:
                return None
            cfg = build_config(data, _config(row))
            conn.execute(
                "UPDATE mcp_servers SET name=?, transport=?, enabled=?, command=?, args_json=?, env_json=?, "
                "url=?, headers_json=?, timeout_seconds=?, allowed_tools_json=?, description=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?", _values(cfg),
            )
            return cfg

    def delete(self, server_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            return bool(conn.execute("DELETE FROM mcp_servers WHERE id=?", (server_id,)).rowcount)
