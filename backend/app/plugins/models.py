"""DSH-style declarative plugin manifest and runtime data contracts."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

PLUGIN_API_VERSION = "1"
PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,62}$")

PluginPermission = Literal[
    "network",
    "watch_context",
    "persona_register",
    "media_search",
    "voice_synthesis",
]
ALLOWED_PERMISSIONS: frozenset[str] = frozenset({
    "network", "watch_context", "persona_register", "media_search", "voice_synthesis",
})
PluginSourceType = Literal["builtin", "catalog", "local_dir", "zip_upload"]


@dataclass(frozen=True)
class PluginToolDecl:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    handler: str = ""  # module:callable or http endpoint path


@dataclass(frozen=True)
class PluginPersonaDecl:
    id: str
    name: str
    tagline: str
    system_prompt: str
    speaking_style: str = ""
    voice_id: str = "zh-CN-XiaoyiNeural"
    avatar_id: str = "builtin-default-3d"
    proactive_mode: str = "balanced"
    spoiler_policy: str = "strict"


@dataclass(frozen=True)
class PluginWatchHookDecl:
    event: Literal["before_chat_prompt", "on_watch_state"]
    handler: str
    description: str = ""


@dataclass(frozen=True)
class PluginSettingField:
    key: str
    label: str
    type: Literal["string", "number", "boolean", "secret"] = "string"
    default: Any = ""
    description: str = ""
    required: bool = False


@dataclass(frozen=True)
class PluginManifest:
    id: str
    name: str
    version: str
    description: str
    author: str = "CineCompanion Community"
    homepage: str = ""
    api_version: str = PLUGIN_API_VERSION
    entrypoint: str = "plugin.py"
    icon: str = "puzzle"
    tags: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    settings_schema: tuple[PluginSettingField, ...] = ()
    tools: tuple[PluginToolDecl, ...] = ()
    personas: tuple[PluginPersonaDecl, ...] = ()
    watch_hooks: tuple[PluginWatchHookDecl, ...] = ()
    media_sources: tuple[str, ...] = ()
    voice_providers: tuple[str, ...] = ()

    def contribution_kinds(self) -> list[str]:
        kinds: list[str] = []
        if self.tools:
            kinds.append("tools")
        if self.personas:
            kinds.append("personas")
        if self.media_sources:
            kinds.append("media_sources")
        if self.voice_providers:
            kinds.append("voice_providers")
        if self.watch_hooks:
            kinds.append("watch_hooks")
        return kinds

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tags"] = list(self.tags)
        data["permissions"] = list(self.permissions)
        data["settings_schema"] = [asdict(f) for f in self.settings_schema]
        data["tools"] = [asdict(t) for t in self.tools]
        data["personas"] = [asdict(p) for p in self.personas]
        data["watch_hooks"] = [asdict(h) for h in self.watch_hooks]
        data["media_sources"] = list(self.media_sources)
        data["voice_providers"] = list(self.voice_providers)
        data["contribution_kinds"] = self.contribution_kinds()
        return data


@dataclass(frozen=True)
class InstalledPlugin:
    id: str
    name: str
    version: str
    source_type: PluginSourceType
    source_ref: str
    install_dir: str
    enabled: bool
    settings: dict[str, Any]
    manifest: PluginManifest
    installed_at: str = ""
    updated_at: str = ""
    load_error: str = ""
    reviewed_digest: str = ""  # Host metadata only; never accepted from a package manifest.

    def redacted_settings(self) -> dict[str, Any]:
        secret_keys = {f.key for f in self.manifest.settings_schema if f.type == "secret"}
        out: dict[str, Any] = {}
        for k, v in self.settings.items():
            if k in secret_keys and isinstance(v, str) and v:
                out[k] = "****" + (v[-4:] if len(v) >= 4 else "")
            else:
                out[k] = v
        return out

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "source_type": self.source_type,
            "source_ref": self.source_ref,
            "enabled": self.enabled,
            "settings": self.redacted_settings(),
            "manifest": self.manifest.to_dict(),
            "installed_at": self.installed_at,
            "updated_at": self.updated_at,
            "load_error": self.load_error,
        }


def parse_manifest(raw: dict[str, Any]) -> PluginManifest:
    if not isinstance(raw, dict):
        raise ValueError("Plugin manifest must be a JSON object")
    pid = str(raw.get("id", "")).strip()
    if not PLUGIN_ID_RE.match(pid):
        raise ValueError("Invalid plugin id: use 2-63 lowercase letters, digits, '-' or '_'")
    name = str(raw.get("name", "")).strip()
    version = str(raw.get("version", "")).strip()
    if not name or not version:
        raise ValueError("Plugin manifest requires non-empty name and version")
    api_version = str(raw.get("api_version", PLUGIN_API_VERSION)).strip()
    if api_version != PLUGIN_API_VERSION:
        raise ValueError(f"Unsupported plugin api_version: {api_version}")
    perms = tuple(str(p).strip() for p in (raw.get("permissions") or []) if str(p).strip())
    invalid_perms = [p for p in perms if p not in ALLOWED_PERMISSIONS]
    if invalid_perms:
        raise ValueError(f"Unknown plugin permissions: {', '.join(invalid_perms)}")
    contributes = raw.get("contributes") if isinstance(raw.get("contributes"), dict) else raw
    tools = tuple(
        PluginToolDecl(
            name=str(t["name"]).strip(),
            description=str(t.get("description", "")).strip(),
            input_schema=t.get("input_schema") if isinstance(t.get("input_schema"), dict) else {"type": "object", "properties": {}},
            handler=str(t.get("handler", "")).strip(),
        )
        for t in (contributes.get("tools") or [])
        if isinstance(t, dict) and str(t.get("name", "")).strip()
    )
    personas = tuple(
        PluginPersonaDecl(
            id=str(p["id"]).strip(),
            name=str(p["name"]).strip(),
            tagline=str(p.get("tagline", "")).strip(),
            system_prompt=str(p.get("system_prompt", "")).strip(),
            speaking_style=str(p.get("speaking_style", "")).strip(),
            voice_id=str(p.get("voice_id", "zh-CN-XiaoyiNeural")).strip() or "zh-CN-XiaoyiNeural",
            avatar_id=str(p.get("avatar_id", "builtin-default-3d")).strip() or "builtin-default-3d",
            proactive_mode=str(p.get("proactive_mode", "balanced")).strip() or "balanced",
            spoiler_policy=str(p.get("spoiler_policy", "strict")).strip() or "strict",
        )
        for p in (contributes.get("personas") or [])
        if isinstance(p, dict) and str(p.get("id", "")).strip() and str(p.get("name", "")).strip()
    )
    watch_hooks = tuple(
        PluginWatchHookDecl(
            event=h["event"],
            handler=str(h.get("handler", "")).strip(),
            description=str(h.get("description", "")).strip(),
        )
        for h in (contributes.get("watch_hooks") or [])
        if isinstance(h, dict) and h.get("event") in ("before_chat_prompt", "on_watch_state") and str(h.get("handler", "")).strip()
    )
    settings_schema = tuple(
        PluginSettingField(
            key=str(f["key"]).strip(),
            label=str(f.get("label", f["key"])).strip(),
            type=f.get("type") if f.get("type") in ("string", "number", "boolean", "secret") else "string",
            default=f.get("default", ""),
            description=str(f.get("description", "")).strip(),
            required=bool(f.get("required", False)),
        )
        for f in (raw.get("settings_schema") or [])
        if isinstance(f, dict) and str(f.get("key", "")).strip()
    )
    return PluginManifest(
        id=pid,
        name=name,
        version=version,
        description=str(raw.get("description", "")).strip(),
        author=str(raw.get("author", "CineCompanion Community")).strip() or "CineCompanion Community",
        homepage=str(raw.get("homepage", "")).strip(),
        api_version=api_version,
        entrypoint=str(raw.get("entrypoint", "plugin.py")).strip() or "plugin.py",
        icon=str(raw.get("icon", "puzzle")).strip() or "puzzle",
        tags=tuple(str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()),
        permissions=perms,
        settings_schema=settings_schema,
        tools=tools,
        personas=personas,
        watch_hooks=watch_hooks,
        media_sources=tuple(str(m).strip() for m in (contributes.get("media_sources") or []) if str(m).strip()),
        voice_providers=tuple(str(v).strip() for v in (contributes.get("voice_providers") or []) if str(v).strip()),
    )
