# CineCompanion 插件开发指南（DSH 风格开放生态 SDK v1）

> 版本：`api_version: "1"`  
> 目标：让社区开发者用 **1 个 `manifest.json` + 1 个 `plugin.py`** 即可为影伴扩展新工具、新角色包、新影视数据源、自定义语音或陪看钩子。

## 1. 插件目录结构

```text
my-cinema-plugin/
├── manifest.json   # 声明插件元信息、权限、配置项和扩展点
└── plugin.py       # 实现声明的 handler 函数（支持 async / sync）
```

打成 `.zip` 压缩包或在「插件生态」页面直接填入本地文件夹路径，即可一键安装、启用和热重载。

## 2. `manifest.json` 规范

```json
{
  "id": "my-cinema-plugin",
  "name": "我的影视插件",
  "version": "1.0.0",
  "api_version": "1",
  "author": "你的名字",
  "description": "为影伴增加豆瓣片单、影史彩蛋或专属角色。",
  "entrypoint": "plugin.py",
  "icon": "sparkles",
  "tags": ["影视", "工具"],
  "permissions": ["network", "watch_context"],
  "settings_schema": [
    {"key": "api_token", "label": "访问密钥", "type": "secret", "default": "", "description": "可选"}
  ],
  "contributes": {
    "tools": [
      {
        "name": "lookup_box_office",
        "description": "查询电影票房与上映口碑",
        "handler": "lookup_box_office",
        "input_schema": {
          "type": "object",
          "properties": {"title": {"type": "string", "description": "电影片名"}},
          "required": ["title"]
        }
      }
    ],
    "personas": [],
    "watch_hooks": [
      {"event": "before_chat_prompt", "handler": "enrich_watch_prompt", "description": "为陪看补充无剧透拍摄背景"}
    ],
    "media_sources": ["custom_box_office"],
    "voice_providers": []
  }
}
```

## 3. 五大扩展点说明

| 扩展点 | 用途 | 宿主自动接入方式 |
| --- | --- | --- |
| `tools` | 新增可供影伴聊天调用的外部/本地工具 | 自动注册为 `plugin__<plugin_id>__<tool_name>`，支持 Function Calling 与非 FC 降级检索 |
| `personas` | 打包发布新伴侣角色（含人设 Prompt、默认音色、形象与陪看风格） | 启用插件时自动同步进角色库，停用时保留用户已有聊天记忆 |
| `watch_hooks` | `before_chat_prompt` / `on_watch_state` 陪看钩子 | 在防剧透截断之后注入无剧透彩蛋/拍摄花絮 |
| `media_sources` | 声明新增的影视/番剧数据源（搭配 `tools` 提供检索） | 在插件生态中展示片源徽章，供聊天检索调用 |
| `voice_providers` | 声明自定义语音扩展能力 | 与本地离线音色/自定义 TTS 槽位协同 |

## 4. `plugin.py` 编写示例

```python
from typing import Any

async def lookup_box_office(arguments: dict[str, Any], ctx: dict[str, Any]) -> str:
    title = str(arguments.get("title", "")).strip()
    settings = ctx.get("settings", {})
    return f"《{title}》示例票房信息（当前自定义参数数：{len(settings)}）"

def enrich_watch_prompt(payload: dict[str, Any], ctx: dict[str, Any]) -> str:
    title = payload.get("media_title", "")
    return f"[插件提示] 若用户询问《{title}》幕后制作，可顺带分享一条无剧透冷知识。" if title else ""
```

## 5. 安全与信任边界

- **信任边界**：已启用的本地/ZIP Python 插件运行在后端进程内，`permissions` 属于声明式能力元数据而非操作系统级沙箱，请只安装来自可信开发者或官方生态目录的插件。
- 所有插件在 `manifest.json` 显式声明 `permissions`（`network` / `watch_context` / `persona_register` / `media_search` / `voice_synthesis`），用户可在「插件生态」页面一目了然查看。
- `type: "secret"` 的配置项在 REST 响应中始终脱敏返回（仅保留末 4 位）。
- ZIP 上传自动校验路径穿越（防 ZipSlip）与文件体积上限；单次工具/钩子调用强制超时隔离，异常不会影响主聊天与陪看。
