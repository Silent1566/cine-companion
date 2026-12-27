"""Install trusted SDK v1 plugins; permissions are declarations, not a Python sandbox."""

from __future__ import annotations

import asyncio
import hashlib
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
from urllib.parse import quote

from app.db.database import Database
from app.mcp.models import McpToolResult, McpToolSpec
from app.plugins.models import PLUGIN_ID_RE, InstalledPlugin, PluginManifest, PluginSourceType, parse_manifest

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
    entry = _relative(manifest.entrypoint)
    if entry.suffix != ".py" or any(p.casefold() == "__pycache__" for p in entry.parts):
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


def _local_path(local_dir: str | Path) -> Path:
    name = str(local_dir).strip().replace("\\", "/")
    if not name or name.startswith("//") or "://" in name:
        raise ValueError("仅支持本机插件目录。")
    path = Path(name).expanduser()
    if any(_linked(part) for part in (path, *path.parents)):
        raise ValueError("插件目录不能包含链接。")
    return path


def _package_digest(source: Path, target: Path | None = None) -> str:
    """Hash the reviewed files and, when installing, stage those same bytes. Never import the source."""
    if _linked(source) or not source.is_dir() or (target and target.is_relative_to(source.resolve())):
        raise ValueError("请选择有效且独立的本地插件目录。")
    digest = hashlib.sha256()
    remaining, count = _MAX_UNPACKED, 0

    def visit(folder: Path) -> None:
        nonlocal remaining, count
        if target:
            (target / folder.relative_to(source)).mkdir()
        for item in sorted(folder.iterdir()):
            count += 1
            if count > 1024 or _linked(item):
                raise ValueError("插件不能包含链接或超过 1024 个条目。")
            if item.is_dir():
                if item.name != "__pycache__":
                    visit(item)
                continue
            if not item.is_file():
                raise ValueError("插件不能包含特殊文件。")
            with item.open("rb") as stream:
                content = stream.read(remaining + 1)
            remaining -= len(content)
            if remaining < 0:
                raise ValueError("插件目录不能超过 10 MB。")
            relative = item.relative_to(source)
            digest.update(relative.as_posix().encode() + b"\0" + hashlib.sha256(content).digest())
            if target:
                (target / relative).write_bytes(content)

    visit(source)
    return digest.hexdigest()


def _version(value: str) -> tuple[int, ...]:
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){0,3}", value):
        raise ValueError("升级版本号须为数字分段，例如 1.2.0。")
    parts = value.split(".")
    return tuple(map(int, parts)) + (0,) * (4 - len(parts))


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


def _load(plugin: InstalledPlugin, *, check_disabled: bool = False) -> _Runtime:
    plugin = replace(plugin, load_error="")
    if not plugin.enabled and not check_disabled:
        return _Runtime(plugin, {})
    manifest = plugin.manifest
    keys = [tool.handler or tool.name for tool in manifest.tools] + [hook.handler for hook in manifest.watch_hooks]
    try:
        root = Path(plugin.install_dir)
        path = root / _relative(manifest.entrypoint)
        if _linked(root) or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid entrypoint")
        if plugin.reviewed_digest and _package_digest(root) != plugin.reviewed_digest:
            return _Runtime(replace(plugin, load_error="安装文件已变化，请重新审查并安装。"), {})
        if not keys and not path.exists():  # Purely declarative packs need no Python.
            return _Runtime(plugin, {})
        # Compile the actual source on reload, even for same-second, same-size edits.
        code = compile(path.read_bytes(), str(path), "exec", dont_inherit=True)
        if not plugin.enabled:  # Validate disabled upgrades without executing the candidate.
            return _Runtime(plugin, {})
        namespace = {"__name__": f"cine_plugin_{plugin.id}", "__file__": str(path)}
        exec(code, namespace)
        handlers = {}
        for key in keys:
            module, _, name = key.rpartition(":")
            if module not in ("", path.stem, path.name) or not callable(namespace.get(name)):
                raise ValueError("Invalid handler")
            handlers[key] = namespace[name]
        # SDK v1 also permits badge-only declarations. Do not turn those into load failures.
        for key in ("search_media", "synthesize_voice"):
            if callable(namespace.get(key)):
                handlers[key] = namespace[key]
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
        self.community_dir = self.root.parent / "community-plugins"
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
                stored = json.loads(row["manifest_json"])
                plugin = InstalledPlugin(
                    id=row["id"], name=row["name"], version=row["version"], source_type=row["source_type"],
                    source_ref=row["source_ref"], install_dir=row["install_dir"], enabled=bool(row["enabled"]),
                    settings=json.loads(row["settings_json"]), manifest=parse_manifest(stored),
                    reviewed_digest=stored.get("_reviewed_digest", ""),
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
        if _linked(self.community_dir) or not self.community_dir.is_dir():
            return items
        # Community offers never join the built-in allowlist, including on reload.
        for folder in sorted(self.community_dir.iterdir()):
            pid = folder.name
            if not PLUGIN_ID_RE.fullmatch(pid) or pid in self._catalog or _linked(folder) or not folder.is_dir():
                continue
            runtime = self._installed.get(pid)
            item = {"id": pid, "name": pid, "official": False, "compatible": False, "version": "—",
                    "description": "", "tags": [], "author": "", "icon": "puzzle",
                    "permissions": [], "contribution_kinds": [], "installed": runtime is not None,
                    "enabled": bool(runtime and runtime.plugin.enabled), "update_available": False}
            try:
                manifest = _read_manifest(folder)
                if manifest.id != pid:
                    raise ValueError("目录名和插件 ID 不一致。")
                version = _version(manifest.version)
                update = bool(runtime and runtime.plugin.source_type == "catalog"
                              and version > _version(runtime.plugin.version))
                item.update(name=manifest.name, version=manifest.version, description=manifest.description,
                            author=manifest.author, icon=manifest.icon, tags=list(manifest.tags),
                            permissions=list(manifest.permissions), contribution_kinds=manifest.contribution_kinds(),
                            compatible=True, digest=_package_digest(folder), update_available=update)
            except (ValueError, OSError, RecursionError):
                item["compatibility_error"] = "插件包无效或版本不兼容，请检查目录名、SDK v1 和版本号。"
            items.append(item)
        return items

    def _save(self, runtime: _Runtime, *, sync_personas: bool = True) -> InstalledPlugin:
        plugin = runtime.plugin
        stored = plugin.manifest.to_dict()
        if plugin.reviewed_digest:
            stored["_reviewed_digest"] = plugin.reviewed_digest
        with closing(self.db.connect()) as conn, conn:
            timestamps = conn.execute(
                """INSERT INTO installed_plugins (id, name, version, source_type, source_ref, install_dir,
                       enabled, settings_json, manifest_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, settings_json=excluded.settings_json,
                       name=excluded.name, version=excluded.version, manifest_json=excluded.manifest_json,
                       source_ref=excluded.source_ref,
                       updated_at=CURRENT_TIMESTAMP RETURNING installed_at, updated_at""",
                (plugin.id, plugin.name, plugin.version, plugin.source_type, plugin.source_ref, plugin.install_dir,
                 plugin.enabled, json.dumps(plugin.settings, allow_nan=False), json.dumps(stored)),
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
                                     str(target), enable, settings, manifest,
                                     reviewed_digest=_package_digest(folder) if managed else "")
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
        source = _local_path(local_dir)
        _read_manifest(source)
        with TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp) / "payload"
            _package_digest(source, folder)
            return self._install(_read_manifest(folder), folder, "local_dir", str(source.resolve()), enable)

    def apply_community(self, plugin_id: str, digest: str, enable: bool = True,
                        update: bool = False) -> InstalledPlugin:
        if not PLUGIN_ID_RE.fullmatch(plugin_id) or plugin_id in self._catalog or not digest:
            raise ValueError("请先审查社区目录中的插件版本。")
        source = _local_path(self.community_dir / plugin_id)
        with TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp) / "payload"
            if _package_digest(source, folder) != digest:
                raise ValueError("插件包已变化，请重新审查。")
            manifest = _read_manifest(folder)
            if manifest.id != plugin_id:
                raise ValueError("插件 ID 不一致。")
            _version(manifest.version)
            if update:
                return self._upgrade(plugin_id, manifest, folder, "catalog", plugin_id)
            return self._install(manifest, folder, "catalog", plugin_id, enable)

    def update_from_dir(self, plugin_id: str, local_dir: str | Path) -> InstalledPlugin:
        source = _local_path(local_dir)
        with TemporaryDirectory(dir=self.root) as tmp:
            folder = Path(tmp) / "payload"
            _package_digest(source, folder)
            return self._upgrade(plugin_id, _read_manifest(folder), folder, "local_dir", str(source.resolve()))

    def _upgrade(self, plugin_id: str, manifest: PluginManifest, folder: Path,
                 source_type: PluginSourceType, source_ref: str) -> InstalledPlugin:
        with self._lock:
            current = self._installed[plugin_id].plugin
            if current.id != manifest.id or current.source_type != source_type:
                raise ValueError("升级来源或插件 ID 不一致。")
            if _version(manifest.version) <= _version(current.version):
                raise ValueError("只能升级到更高版本。")
            target = self.root / _relative(plugin_id)
            if _linked(self.root) or _linked(target) or target != Path(current.install_dir):
                raise ValueError("插件安装路径不一致。")
            fields = {f.key: f.type for f in current.manifest.settings_schema}
            settings = {f.key: current.settings.get(f.key, f.default) if fields.get(f.key) == f.type else f.default
                        for f in manifest.settings_schema}
            manifest = replace(manifest, settings_schema=tuple(
                replace(f, default="") if f.type == "secret" else f for f in manifest.settings_schema
            ))
            candidate = replace(current, name=manifest.name, version=manifest.version, source_ref=source_ref,
                                manifest=manifest, settings=settings, reviewed_digest=_package_digest(folder))
            # Same-volume rename; publish only once the import and the DB transaction both succeed.
            backup = folder.parent / "previous"
            target.rename(backup)
            try:
                folder.rename(target)
                runtime = _load(candidate, check_disabled=True)
                if runtime.plugin.load_error:
                    raise ValueError(runtime.plugin.load_error)
                return self._save(runtime)
            except BaseException:
                if target.exists():
                    target.rename(folder)
                backup.rename(target)
                raise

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
            managed = plugin.source_type in ("local_dir", "zip_upload", "catalog")
            with closing(self.db.connect()) as conn, conn:
                conn.execute("DELETE FROM installed_plugins WHERE id=?", (plugin_id,))
                if managed and target.exists():
                    if _linked(self.root) or _linked(target) or target != Path(plugin.install_dir):
                        raise ValueError("插件安装路径不一致。")
                    shutil.rmtree(target)
            self._installed = {pid: rt for pid, rt in self._installed.items() if pid != plugin_id}
            return True

    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        """MediaSearchAdapter for live, declared SDK v1 sources. Never pass unchecked fields to SQLite."""
        async def fetch(runtime: _Runtime, source: str) -> list[dict]:
            payload = {"query": query, "media_type": media_type, "source": source}
            try:
                rows = await runtime.invoke("search_media", payload, 8.0)
                if not isinstance(rows, list) or self._installed.get(runtime.plugin.id) is not runtime:
                    return []
                results = []
                for row in rows[:100]:
                    if not isinstance(row, dict):
                        continue
                    kind, title, key = row.get("media_type"), row.get("title"), row.get("id")
                    if kind not in ("tv", "movie") or (media_type and kind != media_type):
                        continue
                    if not isinstance(title, str) or not title.strip() or type(key) not in (str, int) or not str(key):
                        continue
                    year = row.get("year")
                    results.append({
                        "media_key": f"plugin:{runtime.plugin.id}:{quote(source, safe='')}:{kind}:{quote(str(key), safe='')}",
                        "media_type": kind, "title": title.strip(),
                        "year": year if type(year) is int and 0 < year < 10000 else None,
                    })
                return results
            except (Exception, SystemExit):
                return []

        batches = await asyncio.gather(*(
            fetch(rt, source) for rt in self._installed.values()
            if "search_media" in rt.handlers and "media_search" in rt.plugin.manifest.permissions
            for source in rt.plugin.manifest.media_sources
        ), return_exceptions=True)
        return [row for batch in batches if isinstance(batch, list) for row in batch]

    async def synthesize_voice(self, selector: str, text: str) -> tuple[bytes, str] | None:
        """Resolve plugin:<id>:<provider>[:voice] per sentence, including after a disable/reload."""
        prefix, _, key = selector.partition(":")
        pid, _, rest = key.partition(":")
        provider, _, voice = rest.partition(":")
        runtime = self._installed.get(pid)
        if prefix != "plugin" or not runtime or "synthesize_voice" not in runtime.handlers:
            return None
        manifest = runtime.plugin.manifest
        if provider not in manifest.voice_providers or "voice_synthesis" not in manifest.permissions:
            return None
        try:
            payload = {"provider": provider, "text": text, "voice": voice}
            audio, fmt = await runtime.invoke("synthesize_voice", payload, 16.0)
            if (self._installed.get(pid) is runtime and isinstance(audio, bytes) and audio
                    and fmt in ("mp3", "wav", "ogg", "flac")):
                return audio, fmt
        except (Exception, SystemExit):
            pass
        return None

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
