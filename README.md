# CineCompanion（影伴）

CineCompanion 是面向个人的 AI 影视陪伴应用，将角色聊天、长期记忆、影视搜索推荐与可导入形象放在一个本地优先的体验中。

## M1 已交付

- 伴侣角色、文字与语音聊天、羁绊成长和可查看/管理的长期记忆。
- TMDB/豆瓣影视搜索、推荐与评分；Edge TTS 及可插拔语音接口。
- React 前端含回忆墙、品味画像、配置中心和内置动态形象。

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

## 路线图

- **M2**：防剧透本地放映室、实时语音打断、弹幕与观影手账。
- **M3**：多角色共看、MCP 影视工具桥、嵌入页与跨端接入套件。
