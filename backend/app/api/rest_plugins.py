"""Management endpoints for plugins installed by a trusted local user."""

import sqlite3
from typing import Any

from fastapi import APIRouter, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, StrictBool

from app.plugins.manager import MAX_UPLOAD_BYTES, PluginManager

router = APIRouter(prefix="/api/v1/plugins", tags=["plugins"])


class InstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    catalog_id: str | None = None
    local_dir: str | None = None
    enable: bool = True
    trusted: StrictBool = False
    digest: str = ""


class SettingsRequest(BaseModel):
    settings: dict[str, Any]


def _change(operation, *args):
    try:
        return operation(*args)
    except KeyError:
        raise HTTPException(404, "未找到该插件。") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (OSError, sqlite3.IntegrityError):
        raise HTTPException(400, "插件文件或角色配置无效，请检查后重试。") from None


@router.get("")
def list_plugins(request: Request) -> dict:
    manager: PluginManager = request.app.state.plugin_manager
    plugins = manager.list_installed()
    return {
        "plugins": [plugin.to_api_dict() for plugin in plugins],
        "tool_count": len(manager.list_tool_specs()),
        "hook_count": sum(len(p.manifest.watch_hooks) for p in plugins if p.enabled and not p.load_error),
    }


@router.get("/catalog")
def list_catalog(request: Request) -> dict:
    return {"catalog": request.app.state.plugin_manager.list_catalog()}


@router.post("/install")
def install_plugin(payload: InstallRequest, request: Request) -> dict:
    manager = request.app.state.plugin_manager
    if bool(payload.catalog_id) == bool(payload.local_dir):
        raise HTTPException(422, "请选择一个插件或本地目录。")
    if payload.catalog_id:
        if payload.digest:
            if not payload.trusted:
                raise HTTPException(422, "请先审查并信任该社区插件。")
            return _change(manager.apply_community, payload.catalog_id, payload.digest, payload.enable).to_api_dict()
        return _change(manager.install_from_catalog, payload.catalog_id, payload.enable).to_api_dict()
    if not payload.trusted:
        raise HTTPException(422, "请先审查并信任本地插件。")
    return _change(manager.install_from_dir, payload.local_dir, payload.enable).to_api_dict()


@router.post("/upload")
def upload_plugin(request: Request, file: UploadFile, enable: bool = True, trusted: bool = False) -> dict:
    if not trusted:
        raise HTTPException(422, "请先审查并信任 ZIP 插件。")
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "插件 ZIP 文件过大。")
    install = request.app.state.plugin_manager.install_from_zip
    return _change(install, data, file.filename or "plugin.zip", enable).to_api_dict()


@router.post("/{plugin_id}/update")
def update_plugin(plugin_id: str, payload: InstallRequest, request: Request) -> dict:
    manager: PluginManager = request.app.state.plugin_manager
    if not payload.trusted or bool(payload.catalog_id) == bool(payload.local_dir):
        raise HTTPException(422, "请选择并确认已审查的升级来源。")
    if payload.local_dir:
        return _change(manager.update_from_dir, plugin_id, payload.local_dir).to_api_dict()
    if payload.catalog_id != plugin_id:
        raise HTTPException(422, "插件 ID 不一致。")
    return _change(manager.apply_community, plugin_id, payload.digest, payload.enable, True).to_api_dict()


@router.post("/{plugin_id}/enable")
def enable_plugin(plugin_id: str, request: Request) -> dict:
    return _change(request.app.state.plugin_manager.set_enabled, plugin_id, True).to_api_dict()


@router.post("/{plugin_id}/disable")
def disable_plugin(plugin_id: str, request: Request) -> dict:
    return _change(request.app.state.plugin_manager.set_enabled, plugin_id, False).to_api_dict()


@router.put("/{plugin_id}/settings")
def update_settings(plugin_id: str, payload: SettingsRequest, request: Request) -> dict:
    return _change(request.app.state.plugin_manager.update_settings, plugin_id, payload.settings).to_api_dict()


@router.delete("/{plugin_id}")
def uninstall_plugin(plugin_id: str, request: Request) -> dict:
    return {"deleted": _change(request.app.state.plugin_manager.uninstall, plugin_id), "id": plugin_id}


@router.post("/reload")
def reload_plugins(request: Request) -> dict:
    _change(request.app.state.plugin_manager.reload)
    return list_plugins(request)
