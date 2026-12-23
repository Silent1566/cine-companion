# CineCompanion（影伴）

CineCompanion 是面向个人的 AI 影视陪伴应用，将角色聊天、长期记忆、影视搜索推荐与可导入形象放在一个本地优先的体验中。

## M1 已交付

- 伴侣角色、文字与语音聊天、羁绊成长和可查看/管理的长期记忆。
- TMDB/豆瓣影视搜索、推荐与评分；Edge TTS 及可插拔语音接口。
- React 前端含回忆墙、品味画像、配置中心和基础 3D 形象。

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
