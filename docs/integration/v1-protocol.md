# CineCompanion（影伴）跨端 `v1` 协议与接入契约

> 版本：`v1.0`（冻结）  
> 适用客户端：独立 Web 端、`webhtv-pc`（Flutter 桌面端）、WebHTV Android（Mobile / Leanback）

## 1. 鉴权规则

- 当服务端设置了 `CINE_API_TOKEN` 时：
  - 所有受保护 REST 接口（`/api/v1/*`，`/api/v1/health` 除外）必须携带：`Authorization: Bearer <token>`。
  - WebSocket 连接支持 `?token=<token>` 查询参数或首帧鉴权。
- 未设置 `CINE_API_TOKEN` 且仅监听本机回环时，进入免密本地模式。

## 2. REST 接口总览（`/api/v1`）

| 分组 | 方法与路径 | 说明 |
| --- | --- | --- |
| 系统 | `GET /api/v1/health` | 健康检查、版本、`capabilities`（含 `tools_ready`、`watch_ready`、`mcp_enabled_count`） |
| 鉴权 | `GET /api/v1/auth/check` | 校验当前 Bearer Token 是否有效 |
| 角色 | `GET/POST /api/v1/personas`, `PATCH/DELETE /api/v1/personas/{id}` | 伴侣列表、创建、编辑、删除 |
| 养成 | `GET /api/v1/personas/{id}/bond` | 羁绊阶段、累计陪看分钟/部数、里程碑、品味画像 |
| 记忆 | `GET/POST /api/v1/personas/{id}/memories`, `PATCH/DELETE /api/v1/memories/{id}` | 长期记忆管理 |
| 手账 | `GET/POST /api/v1/personas/{id}/diaries`, `PATCH/DELETE /api/v1/diaries/{id}` | 观影手账（共同回忆墙） |
| 影视 | `GET /api/v1/cine/search`, `POST /api/v1/cine/recommend`, `GET/PUT /api/v1/cine/media/{media_key}`, `POST /api/v1/cine/ratings` | TMDB/豆瓣搜索、个性化推荐、片单同步、三方打分对照 |
| 陪看会话（M2/M3） | `POST /api/v1/watch/sessions`, `GET /api/v1/watch/sessions`, `GET/PATCH /api/v1/watch/sessions/{id}`, `POST /api/v1/watch/sessions/{id}/end`, `GET /api/v1/watch/sessions/{id}/context` | 创建单人/多角色陪看、更新陪看档位/参与者、结束自动生成手账与羁绊结算、防剧透上下文预览 |
| 外部工具（M3 MCP） | `GET /api/v1/mcp/presets`, `GET/POST /api/v1/mcp/servers`, `PATCH/DELETE /api/v1/mcp/servers/{id}`, `POST /api/v1/mcp/servers/test`, `GET /api/v1/mcp/tools` | stdio 与 Streamable HTTP MCP 扩展管理 |
| 语音与形象 | `POST /api/v1/voice/transcribe`, `POST /api/v1/voice/tts`, `GET/POST /api/v1/avatars` | STT 转写、TTS 合成、VRM/Live2D 形象资产 |
| 配置 | `GET/PUT /api/v1/config/providers`, `POST /api/v1/config/providers/chat/test` | 模型/语音/数据源槽位配置与网关测试 |

## 3. 统一媒体身份 `MediaRef`

```json
{
  "media_key": "tmdb:tv:1399",
  "media_type": "tv",
  "title": "权力的游戏",
  "original_title": "Game of Thrones",
  "year": 2011,
  "tmdb_id": 1399,
  "imdb_id": "tt0944947",
  "douban_id": "3016187",
  "season": 1,
  "episode": 4,
  "source_ref": { "site_key": "webhtv-site", "vod_id": "12345" }
}
```

## 4. WebSocket 实时协议

- 单角色会话：`ws://<host>:8765/ws/v1/session/{persona_id}`
- 多角色共看房间（M3）：`ws://<host>:8765/ws/v1/watch/room/{watch_session_id}`
- 统一信封：`{ "type": string, "id": string, "ts": number, "payload": object }`

### 4.1 客户端上行消息

| `type` | `payload` 字段 | 说明 |
| --- | --- | --- |
| `chat.send` | `{ text, request_tts?, use_tools?, episode_progress?, watch_session_id?, target_persona_id? }` | 发送聊天；若信封 `id` 非空，服务端将其用作 `turn_id` 以便随时打断 |
| `audio.interrupt` | `{ turn_id }` | 立即中断正在思考/查资料/流式输出或语音合成的回合 |
| `watch.state` | `{ watch_session_id, media_ref?, position_ms, duration_ms, is_playing }` | 同步播放器进度与状态 |
| `watch.subtitle_window` | `{ watch_session_id, position_ms, cues: [{ start_ms, end_ms, text }] }` | 仅推送已播放字幕窗口，服务端仍做严格防剧透二次截断 |
| `watch.keyframe` | `{ watch_session_id, position_ms, image_base64, frame_hash, diff_score, reason: "change"|"user_ask" }` | 仅在 8×8 帧差超阈值或用户主动提问时上传压缩关键帧 |
| `watch.proactive_mode` | `{ watch_session_id, mode: "quiet"|"balanced"|"chatty" }` | 实时切换陪看插话档位 |

### 4.2 服务端下行消息

| `type` | `payload` 字段 | 说明 |
| --- | --- | --- |
| `chat.status` | `{ turn_id, persona_id?, persona_name?, stage: "thinking"|"tooling"|"streaming", message }` | 实时思考/核对/生成状态反馈 |
| `tool.call` | `{ turn_id, call_id, tool_name, server_name, status: "running"|"done"|"error", summary?, duration_ms? }` | 外部 MCP / 内置片库检索状态 |
| `chat.delta` | `{ turn_id, persona_id?, persona_name?, delta }` | 流式回复增量文本 |
| `chat.done` | `{ turn_id, persona_id?, persona_name?, full_text, emotion }` | 回复结束与最终情感 |
| `avatar.command` | `{ turn_id?, persona_id?, emotion, intensity, gesture, look_at, speaking }` | 统一虚拟形象驱动指令 |
| `voice.chunk` | `{ turn_id, persona_id?, seq, format: "mp3"|"wav", audio_base64, text }` | 按句流式语音分片 |
| `danmaku.push` | `{ watch_session_id, persona_id?, persona_name?, text, emotion, playback_ms, style }` | 陪看主动弹幕吐槽 |
| `watch.control_suggestion` | `{ watch_session_id, persona_id?, persona_name?, action: "pause"|"seek_relative", delta_ms?, reason }` | 建议暂停或回退重看 |
| `memory.updated` | `{ persona_id, added_count, diary_id?, new_milestone? }` | 记忆巩固或手账/里程碑更新通知 |
| `error` | `{ code, message, retryable }` | 结构化错误提示（不断链） |

## 5. 极简嵌入形象页 `/embed/avatar`（供 Flutter / Android WebView 复用）

- 地址：`http://<host>:8765/embed/avatar?persona_id=persona-default&bg=transparent&compact=1&token=<optional>`
- 宿主驱动（`window.postMessage`）：
  - 驱动表情：`{ "source": "cine-host", "type": "avatar.command", "payload": { "emotion": "amused", "intensity": 0.8, "gesture": "nod", "look_at": "screen", "speaking": true } }`
  - 驱动口型：`{ "source": "cine-host", "type": "mouth.open", "payload": { "level": 0.65 } }`
