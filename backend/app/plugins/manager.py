"""Install trusted SDK v1 plugins; permissions are declarations, not a Python sandbox."""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import re
import shutil
import sqlite3
import stat
import time
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from typing import Any

from app.db.database import Database
from app.mcp.models import McpToolResult, McpToolSpec
from app.plugins.models import InstalledPlugin, PluginManifest, PluginSourceType, parse_manifest

_MAX_UNPACKED = 10 * 1024 * 1024
MAX_UPLOAD_BYTES = _MAX_UNPACKED + 1024 * 1024  # allow for ZIP headers
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", re.I)


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _relative(name: str) -> Path:
    """Check both Windows and POSIX paths before joining to any host directory."""
    parts = name.replace("\\", "/").split("/")
    if any(not p or p.endswith((".", " ")) or ":" in p or "\x00" in p or _RESERVED.fullmatch(p) for p in parts):
        raise ValueError("插件包含不安全的相对路径。")
    return Path(*parts)


def _read_manifest(root: Path) -> PluginManifest:
    path = root / "manifest.json"
    if _linked(root) or _linked(path) or not path.is_file():
        raise ValueError("插件目录缺少有效的 manifest.json。")
    try:
        manifest = parse_manifest(json.loads(path.read_text(encoding="utf-8-sig")))
    except (TypeError, KeyError, RecursionError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError("插件 manifest.json 格式不正确。") from exc
    _relative(manifest.id)
    if _relative(manifest.entrypoint).suffix != ".py":
        raise ValueError("插件入口必须是插件目录内的 Python 文件。")
    if len({f.key for f in manifest.settings_schema}) != len(manifest.settings_schema):
        raise ValueError("插件配置键不能重复。")
    if any(f.type == "secret" and not isinstance(f.default, str) for f in manifest.settings_schema):
        raise ValueError("插件密钥默认值必须是字符串。")
    if len({t.name for t in manifest.tools}) != len(manifest.tools):
        raise ValueError("插件工具名不能重复。")
    return manifest


def _extract(data: bytes, stage: Path) -> Path:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("插件 ZIP 文件过大。")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 1024 or sum(item.file_size for item in entries) > _MAX_UNPACKED:
                raise ValueError("插件解压后不能超过 10 MB 或 1024 个条目。")
            seen = set()
            for item in entries:
                path = stage / _relative(item.orig_filename.removesuffix("/"))
                kind = stat.S_IFMT(item.external_attr >> 16)
                if kind not in (0, stat.S_IFDIR, stat.S_IFREG) or item.flag_bits & 1:
                    raise ValueError("插件 ZIP 不支持链接、特殊文件或加密文件。")
                key = str(path).casefold()
                if key in seen:
                    raise ValueError("插件 ZIP 包含重复路径。")
                seen.add(key)
                if item.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, path.open("xb") as target:
                        shutil.copyfileobj(source, target)
    except (OSError, RuntimeError, zipfile.BadZipFile, EOFError, zlib.error) as exc:
        raise ValueError("无法读取插件 ZIP 文件。") from exc
    children = list(stage.iterdir())
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return stage


def _copy_local(source: Path, target: Path) -> None:
    if _linked(source) or not source.is_dir() or target.is_relative_to(source.resolve()):
        raise ValueError("请选择有效且独立的本地插件目录。")
    target.mkdir()
    for item in source.iterdir():
        if _linked(item):
            raise ValueError("插件不能包含符号链接。")
        if item.is_dir():
            if item.name != "__pycache__":
                _copy_local(item, target / item.name)
        elif item.is_file():
            shutil.copyfile(item, target / item.name)
        else:
            raise ValueError("插件不能包含特殊文件。")


@dataclass(frozen=True)
class _Runtime:
    plugin: InstalledPlugin
    handlers: dict[str, Callable]

    async def invoke(self, key: str, payload: dict[str, Any], timeout: float) -> Any:
        handler = self.handlers[key]
        ctx = {"plugin_id": self.plugin.id, "settings": deepcopy(self.plugin.settings)}
        async with asyncio.timeout(timeout):
            if inspect.iscoroutinefunction(handler):
                return await handler(deepcopy(payload), ctx)
            result = await asyncio.to_thread(handler, deepcopy(payload), ctx)
            return await result if inspect.isawaitable(result) else result


def _load(plugin: InstalledPlugin) -> _Runtime:
    plugin = replace(plugin, load_error="")
    if not plugin.enabled:
        return _Runtime(plugin, {})
    manifest = plugin.manifest
    keys = [tool.handler or tool.name for tool in manifest.tools] + [hook.handler for hook in manifest.watch_hooks]
    try:
        root = Path(plugin.install_dir)
        path = root / _relative(manifest.entrypoint)
        if _linked(root) or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid entrypoint")
        if not keys and not path.exists():  # Purely declarative packs need no Python.
            return _Runtime(plugin, {})
        namespace = {"__name__": f"cine_plugin_{plugin.id}", "__file__": str(path)}
        # Compile the actual source on reload, even for same-second, same-size edits.
        exec(compile(path.read_bytes(), str(path), "exec", dont_inherit=True), namespace)
        handlers = {}
        for key in keys:
            module, _, name = key.rpartition(":")
            if module not in ("", path.stem, path.name) or not callable(namespace.get(name)):
                raise ValueError("Invalid handler")
            handlers[key] = namespace[name]
        return _Runtime(plugin, handlers)
    except (Exception, SystemExit) as exc:
        error = f"插件入口或处理函数加载失败（{type(exc).__name__}）。"
        return _Runtime(replace(plugin, load_error=error), {})


def _sync_personas(conn: sqlite3.Connection, manifest: PluginManifest) -> None:
    # REPLACE would delete the old row, cascading to its chat, memories and watch history.
    for persona in manifest.personas:
        conn.execute(
            """INSERT INTO personas (id, name, tagline, system_persona, speaking_style,
                   tts_voice, avatar_asset_id, watch_chattiness) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   name=excluded.name, tagline=excluded.tagline, system_persona=excluded.system_persona,
                   speaking_style=excluded.speaking_style, tts_voice=excluded.tts_voice,
                   avatar_asset_id=excluded.avatar_asset_id, watch_chattiness=excluded.watch_chattiness,
                   updated_at=CURRENT_TIMESTAMP WHERE personas.id LIKE 'plugin-%'""",
            (persona.id, persona.name, persona.tagline, persona.system_prompt, persona.speaking_style,
             persona.voice_id, persona.avatar_id, persona.proactive_mode),
        )


class PluginManager:
    def __init__(self, db: Database, data_dir: Path, builtin_dir: Path | None = None) -> None:
        self.db = db
        self.root = Path(data_dir).resolve() / "plugins"
        self.builtin_dir = Path(builtin_dir).resolve() if builtin_dir else Path(__file__).resolve().parents[2] / "plugins"
        if _linked(self.root):
            raise ValueError("插件安装目录不能是符号链接。")
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self._catalog: dict[str, tuple[PluginManifest, Path]] = {}
        self._installed: dict[str, _Runtime] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            catalog = {}
            for path in sorted(self.builtin_dir.glob("*/manifest.json")):
                try:
                    manifest = _read_manifest(path.parent)
                except (ValueError, OSError):
                    continue
                catalog[manifest.id] = (manifest, path.parent)
            with closing(self.db.connect()) as conn:
                rows = conn.execute("SELECT * FROM installed_plugins ORDER BY rowid").fetchall()
            installed = {}
            for row in rows:
                plugin = InstalledPlugin(
                    id=row["id"], name=row["name"], version=row["version"], source_type=row["source_type"],
                    source_ref=row["source_ref"], install_dir=row["install_dir"], enabled=bool(row["enabled"]),
                    settings=json.loads(row["settings_json"]), manifest=parse_manifest(json.loads(row["manifest_json"])),
                    installed_at=row["installed_at"], updated_at=row["updated_at"],
                )
                installed[plugin.id] = _load(plugin)
            self._catalog, self._installed = catalog, installed

    def list_installed(self) -> list[InstalledPlugin]:
        return [runtime.plugin for runtime in self._installed.values()]

    def list_catalog(self) -> list[dict[str, Any]]:
        items = []
        for pid, (manifest, _) in self._catalog.items():
            runtime = self._installed.get(pid)
            items.append({
                "id": pid, "name": manifest.name, "version": manifest.version, "author": manifest.author,
                "description": manifest.description, "icon": manifest.icon, "tags": list(manifest.tags),
                "permissions": list(manifest.permissions), "contribution_kinds": manifest.contribution_kinds(),
                "installed": runtime is not None, "enabled": bool(runtime and runtime.plugin.enabled), "official": True,
            })
        return items

    def _save(self, runtime: _Runtime, *, sync_personas: bool = True) -> InstalledPlugin:
        plugin = runtime.plugin
        with closing(self.db.connect()) as conn, conn:
            timestamps = conn.execute(
                """INSERT INTO installed_plugins (id, name, version, source_type, source_ref, install_dir,
                       enabled, settings_json, manifest_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, settings_json=excluded.settings_json,
                       updated_at=CURRENT_TIMESTAMP RETURNING installed_at, updated_at""",
                (plugin.id, plugin.name, plugin.version, plugin.source_type, plugin.source_ref, plugin.install_dir,
                 plugin.enabled, json.dumps(plugin.settings, allow_nan=False), json.dumps(plugin.manifest.to_dict())),
            ).fetchone()
            if sync_personas and plugin.enabled and not plugin.load_error:
                _sync_personas(conn, plugin.manifest)
        plugin = replace(plugin, **dict(timestamps))
        # Publish a snapshot so chat requests never iterate a mutating registry or wait on plugin imports.
        self._installed = {**self._installed, plugin.id: replace(runtime, plugin=plugin)}
        return plugin

    def _install(self, manifest: PluginManifest, folder: Path, source_type: PluginSourceType,
                 source_ref: str, enable: bool) -> InstalledPlugin:
        with self._lock:
            if manifest.id in self._installed:
                raise ValueError("该插件已安装，请先卸载旧版本。")
            managed = source_type != "builtin"
            target = self.root / manifest.id if managed else folder
            settings = {f.key: f.default for f in manifest.settings_schema}
            # Schema defaults are public in the REST manifest; never echo a bundled secret.
            manifest = replace(manifest, settings_schema=tuple(
                replace(f, default="") if f.type == "secret" else f for f in manifest.settings_schema
            ))
            plugin = InstalledPlugin(manifest.id, manifest.name, manifest.version, source_type, source_ref,
                                     str(target), enable, settings, manifest)
            if managed:
                if target.exists() or _linked(target) or _linked(self.root):
                    raise ValueError("插件安装目录已被占用。")
                folder.rename(target)
            try:
                return self._save(_load(plugin))
            except Exception:
                if managed:
                    shutil.rmtree(target)
                raise

    def install_from_catalog(self, catalog_id: str, enable: bool = True) -> InstalledPlugin:
        manifest, folder = self._catalog[catalog_id]
        return self._install(manifest, folder, "builtin", catalog_id, enable)

    def install_from_dir(self, local_dir: str | Path, enable: bool = True) -> InstalledPlugin:
        source = Path(local_dir).expanduser()
        _read_manifest(source)
        with TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp) / "payload"
            _copy_local(source, folder)
            return self._install(_read_manifest(folder), folder, "local_dir", str(source.resolve()), enable)

    def install_from_zip(self, zip_bytes: bytes, filename: str = "plugin.zip", enable: bool = True) -> InstalledPlugin:
        with TemporaryDirectory(dir=self.root) as tmp:
            folder = _extract(zip_bytes, Path(tmp))
            return self._install(_read_manifest(folder), folder, "zip_upload", Path(filename).name, enable)

    def set_enabled(self, plugin_id: str, enabled: bool) -> InstalledPlugin:
        with self._lock:
            plugin = self._installed[plugin_id].plugin
            return self._save(_load(replace(plugin, enabled=enabled)))

    def update_settings(self, plugin_id: str, settings: dict[str, Any]) -> InstalledPlugin:
        with self._lock:
            runtime = self._installed[plugin_id]
            plugin = runtime.plugin
            fields = {f.key: f for f in plugin.manifest.settings_schema}
            if settings.keys() - fields.keys():
                raise ValueError("存在未声明的插件配置项。")
            updated = dict(plugin.settings)
            types = {"secret": (str,), "string": (str,), "number": (float, int), "boolean": (bool,)}
            for key, value in settings.items():
                kind = fields[key].type
                if kind == "secret" and (value is None or value == "" or str(value).startswith("****")):
                    continue
                if type(value) not in types[kind]:
                    raise ValueError("插件配置值的类型不正确。")
                updated[key] = value
            return self._save(replace(runtime, plugin=replace(plugin, settings=updated)), sync_personas=False)

    def uninstall(self, plugin_id: str) -> bool:
        with self._lock:
            plugin = self._installed[plugin_id].plugin
            target = self.root / _relative(plugin.id)
            managed = plugin.source_type in ("local_dir", "zip_upload")
            with closing(self.db.connect()) as conn, conn:
                conn.execute("DELETE FROM installed_plugins WHERE id=?", (plugin_id,))
                if managed and target.exists():
                    if _linked(self.root) or _linked(target) or target != Path(plugin.install_dir):
                        raise ValueError("插件安装路径不一致。")
                    shutil.rmtree(target)
            self._installed = {pid: rt for pid, rt in self._installed.items() if pid != plugin_id}
            return True

    def _tools(self) -> Iterator[tuple[_Runtime, McpToolSpec, str]]:
        for runtime in self._installed.values():
            plugin = runtime.plugin
            if not plugin.enabled or plugin.load_error:
                continue
            for tool in plugin.manifest.tools:
                spec = McpToolSpec(
                    qualified_name=f"plugin__{plugin.id}__{tool.name}", name=tool.name,
                    server_id=f"plugin:{plugin.id}", server_name=f"插件·{plugin.name}",
                    description=tool.description, input_schema=tool.input_schema,
                )
                yield runtime, spec, tool.handler or tool.name

    def list_tool_specs(self) -> list[McpToolSpec]:
        return [spec for _, spec, _ in self._tools()]

    async def execute_tool(self, qualified_name: str, arguments: dict[str, Any],
                           timeout_seconds: float = 10.0) -> McpToolResult:
        for runtime, spec, handler in self._tools():
            if spec.qualified_name != qualified_name:
                continue
            started = time.perf_counter()
            try:
                value = await runtime.invoke(handler, arguments, timeout_seconds)
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                ok = True
            except TimeoutError:
                text, ok = "插件工具执行超时。", False
            except (Exception, SystemExit):
                text, ok = "插件工具执行失败，请检查配置。", False
            return McpToolResult(
                ok=ok, text=text[:12000], is_error=not ok, truncated=len(text) > 12000,
                duration_ms=int((time.perf_counter() - started) * 1000),
                server_name=spec.server_name, tool_name=spec.name,
            )
        return McpToolResult(False, "插件工具未启用或不存在。", is_error=True, tool_name=qualified_name)

    async def run_watch_hooks(self, event: str, payload: dict[str, Any],
                              timeout_seconds: float = 3.0) -> list[str]:
        async def snippet(runtime: _Runtime, handler: str) -> str:
            try:
                result = await runtime.invoke(handler, payload, timeout_seconds)
                return result.strip() if isinstance(result, str) else ""
            except (Exception, SystemExit, asyncio.CancelledError):
                return ""

        calls = [snippet(runtime, hook.handler) for runtime in self._installed.values()
                 if runtime.plugin.enabled and not runtime.plugin.load_error
                 for hook in runtime.plugin.manifest.watch_hooks if hook.event == event]
        return [text for text in await asyncio.gather(*calls) if text]
