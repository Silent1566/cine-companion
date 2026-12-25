# CineCompanion（影伴）

CineCompanion 是面向个人的 AI 影视陪伴应用，将角色聊天、长期记忆、影视搜索推荐与可导入形象放在一个本地优先的体验中。

## 已交付里程碑（M1 + M2 + M3 完整版）

- **M1 核心底座**：三内置伴侣角色（小影/阿澈/栗子）、文字/语音对话（实时思考动效与安全 Markdown）、四层长期记忆与羁绊成长、TMDB/豆瓣搜索推荐与三方打分、VRM/Live2D 形象导入。
- **M2 防剧透陪看与实时语音**：内置本地放映室（视频 + SRT/ASS/VTT 字幕解析）、桌面/窗口捕获（`getDisplayMedia` + 8×8 帧差抽帧）、严格服务端时间码防剧透闸门、主动弹幕与档位秒切（`quiet`/`balanced`/`chatty`）、建议暂停/回退提示、完播自动生成可编辑观影手账与羁绊推进、实时 VAD 语音打断。
- **M3 多角色共看、MCP 工具桥与跨端套件**：多伴侣同房间轮流吐槽且记忆/手账完全隔离（`/ws/v1/watch/room/{id}`）、标准 MCP（`stdio` + `streamable_http`）与一键预设 `dsh-free-search-mcp`、极简嵌入页 `/embed/avatar`、冻结的 `v1` 协议文档与 Flutter/Android 接入示例（见 `docs/integration/`）。
- **本地分层模型与离线语音中心**：硬件自动探测与性价比推荐，支持 4 档本地小模型（`Qwen3.5-2B` / `4B 默认推荐` / `9B` / `Qwen4-35B-A3B`）一键拉取切换与混合路由，以及纯 CPU 离线中文语音（`Kokoro v1.1` / `MeloTTS` TTS + `SenseVoice Small` STT）。
- **DSH 风格插件化开放生态**：声明式 `manifest.json` + `plugin.py` 规范（工具、角色包、片源、语音、陪看钩子五大扩展点），支持市场一键安装、本地目录与 `.zip` 上传、配置脱敏、热重载，内置 3 个示范插件与完整 SDK 文档（见 [`docs/plugins/plugin-sdk.md`](docs/plugins/plugin-sdk.md)）。

## PC 一键启动

安装 Python 3.12、uv 与 Node.js 22/pnpm。首次启动会同步后端依赖并构建前端：

```powershell
./scripts/start.ps1
```

```bash
chmod +x scripts/start.sh
./scripts/start.sh
```

使用 `-Rebuild` / `--rebuild` 重新构建前端；使用 `-NoBrowser` / `--no-browser` 不自动打开浏览器。访问 `http://127.0.0.1:8765`。

## 连接对话模型

在「配置中心」分别设置两个连接：

- **影伴服务**：从影伴自身的网页打开时使用当前站点，地址留空。只有设置了 `CINE_API_TOKEN` 才需要填写影伴访问令牌。这里不填模型地址或 API Key。
- **对话模型**：选择 OpenAI 兼容服务，填写从影伴后端能访问的接口地址（例如 `http://<网关主机>:<端口>/v1`）、网关实际提供的模型 ID，以及网关要求的 API Key。点击模型连接测试会向网关发送一条简短请求，可能产生少量用量；测试成功后再保存。

如果影伴已连接但对话失败，检查模型 ID 和 Key 的权限。Docker 中的 `127.0.0.1` 指向容器本身，不是宿主机。

## 切换影伴

在陪伴舞台选择小影、阿澈或橘白猫栗子。三位影伴分别保留自己的记忆和羁绊。只想换外观时，在形象管理中给当前影伴分配形象，无需新建角色。已有数据库会在新版后端首次启动时自动升级，无需删除 `data`。

## 下载诊断日志和排查问题

在问题复现后、重启影伴服务前，打开 **配置中心 → 本地 AI 中心 → 下载诊断报告**。浏览器会保存 `cine-companion-diagnostics-*.json`，不会自动上传。报告包含服务版本、硬件、模型安装进度，以及当前服务进程最近 100 条状态记录（如检索和画面识别耗时）。不包含聊天正文、工具参数或结果、画面、字幕、原始报错、密钥和文件路径。分享前可以用文本编辑器检查内容。

- **联网核对慢**：每个角色的一次回答最多执行 3 次工具调用，相同工具和参数只执行一次。工具发现、调用规划和执行共享约 12 秒预算，独立的只读检索可并发。超时后使用已返回的资料继续回答，最终生成和语音播放不计入这 12 秒。无需核对资料时可关闭「联网核对」。
- **模型下载**：在影伴后端所在的电脑上[安装并启动 Ollama](https://ollama.com/download)。离线时点模型卡片的「检测并下载」查看步骤，启动后点「检测并继续下载」。只有检测到服务在线才会提交下载，下载后需手动切换模型。
- **窗口陪看**：「已发送」只表示已传出关键帧。等识别状态返回后再提问，必要时点「看一眼当前画面」。关键帧识别可能遗漏硬字幕，逐句核对请优先导入字幕文件。

## 外部工具与 MCP 插件

影伴聊天默认已打通内置影视片库（TMDB / 豆瓣 / 本地缓存），并在「配置中心 -> 外部工具与 MCP 插件」支持标准 **MCP（Model Context Protocol）** 外部服务（`stdio` 与 `streamable_http` 传输协议）：

- **一键接入免 Key 联网搜索**：点击预设「DSH 免费联网搜索」（`npx -y -p dsh-free-search dsh-free-search-mcp`，需本机已安装 Node.js / `npx`），可先点击「测试连接」预览可用工具再保存。
- **中转模型兼容与防剧透**：支持 OpenAI 原生 Function Calling；若上游中转网关不支持 `tools` 参数，后端会自动降级为按需检索注入，并全程遵守当前防剧透进度锁。
- **随时开关**：在陪伴舞台输入区可一键开关「工具核对」，回复过程中会展示实时工具调用状态。

## Docker 部署

复制 `.env.example` 为 `.env`，按需配置密钥，然后运行 `docker compose up -d`。服务映射到 `8765`，SQLite 与上传资源保存在 `./data`。

## 环境变量

| 变量 | 作用 | 默认值 |
| --- | --- | --- |
| `CINE_HOST` / `CINE_PORT` | PC 本地启动监听地址与端口（Docker 固定绑定 `0.0.0.0:8765`，端口映射见 compose） | `127.0.0.1` / `8765` |
| `CINE_DATA_DIR` | 数据与上传目录；相对路径相对仓库根目录解析 | `<repo>/data` |
| `CINE_API_TOKEN` | API 认证令牌 | 空（可选） |
| `CINE_CHAT_BASE_URL` / `CINE_CHAT_MODEL` / `CINE_CHAT_API_KEY` | OpenAI 兼容聊天模型 | 空（可选） |
| `TMDB_API_KEY` | TMDB 影视数据 | 空（可选） |

## API 与形象导入

REST API 位于 `/api/v1/*`，健康检查为 `GET /api/v1/health`；实时会话使用 `/ws/v1/*`。设置令牌时，受保护接口通过 Bearer Token 认证。形象页支持用户导入自己的 VRM 或 Live2D 资源；仓库不附带受限授权模型。

## 跨端接入（面向 `webhtv-pc` / Android）

- 完整 `v1` REST / WebSocket 契约见 [`docs/integration/v1-protocol.md`](docs/integration/v1-protocol.md)。
- 嵌入形象页：`/embed/avatar?persona_id=persona-default&bg=transparent&compact=1`（支持 `window.postMessage` 同步表情与口型）。
- 参考接入代码：[`docs/integration/flutter_client_example.dart`](docs/integration/flutter_client_example.dart) 与 [`docs/integration/android_client_example.kt`](docs/integration/android_client_example.kt)。
