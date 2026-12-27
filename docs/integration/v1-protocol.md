# CineCompanion（影伴）跨端 `v1` 协议与接入契约

## Windows 播放器连接与共享边界（M4）

- 不用先播放影片。打开影伴「配置中心 → WebHTV PC 联动」核对本机服务，然后在 WebHTV「设置 → 偏好 → 影伴陪看」填写数字环回地址（默认 `http://127.0.0.1:8765`），按服务要求填写令牌、测试连接并选择角色。连接测试不会开始分享。播放时在画面上右键，选择「AI 陪看 → 影伴陪看」显式开始；「AI 陪看 → 影伴设置」可返回配置。需要鉴权时，PC 的 HTTP 和 WebSocket 均使用 `Authorization: Bearer <令牌>`，不把令牌写入链接。
- 使用 `client_type=webhtv_pc`，媒体引用不含站源、播放地址或文件路径。提问前依次发送 `watch.state`、`watch.subtitle_window`、需要识图且可用时的 `watch.keyframe`，最后 `chat.send`。发送帧时，进度、字幕窗口与帧使用取帧开始时的同一个 `position_ms`。
- 陪看字幕窗口最多 30 条，含最近 120 秒的已结束台词和**此刻已显示**的台词。先按轨道延迟校正起止时间。若 `start <= position_ms < end`，发送实际起点（最小为 0）和 `end_ms=position_ms`，不发送原结束时间或下一句；刚开始的观测允许起止相等。服务端仍要求 `start_ms <= end_ms <= position_ms`，空窗口清除本次证据。两种防剧透模式边界相同。独立只读 MCP 仍只提供已结束的字幕。
- 新版 WebHTV PC 在本机用合成问句训练的小分类器先判断意图，不训练个人数据。剧情追问优先关联本次时间线的原问题与已播证据，不因提问一律等待识图；需要看画面才附加提问帧。
- 识诗有可用当前台词时直接用文字；无文本、只有历史或当前对白无关时才请求提问帧。明确要求看画面读字也可请求提问帧。`read_screen_text=true` 只对 PC 的 `user_ask` 生效，允许读出与导入台词不同的硬字幕。普通场景变化仍优先用导入台词。
- 读字提问帧会同时启动 Windows 本机 OCR 和已配置并授权的视觉识别。已传入疑似五七言的候选台词时可直接开始文字首答，画面只作备用。否则先读到非空且不同于当前导入台词的文字，就开始流式回答，不等另一项。仅有场景描述不是读到了字。无视觉授权时仅本机读取底部字幕区；只读到文字不代表识别了场景。后台灰度采样不参与这一竞速。
- PC 单人读字提问的另一项只供这一轮临时参考。首答已解就取消，不再等结果；首答未解且后到文字提供新线索，最多用一次纯文字请求补答，仍是同一个 `turn_id`、一条 `chat.done`。首答流结束后最多再等 4 秒取证、6 秒生成补充。换帧、换会话、打断或信息重复时不补答。取消不能撤回已发送的图像。旧版后端可能仍先等待视觉结果。
- 「防剧透」默认关，偏好按作品仅存于播放器本机（哈希键和开关值）。关时仅按所问范围回答，包括明确询问后续或结局；可附精确匹配的本集缓存简介，不等于已播事实。开时只依据已播进度。切换时清除引用与旧会话回答。未显式传值的客户端、非 PC 和主动短句保持严格。任何模式都不能附带未播原字幕或弹幕。
- 同连接、同集、同时间线临时保留至多 256 条已播台词，每条最多 240 字；检索时最多取 5 条历史线索。引用只传助手消息 ID，补充最近 4 次对话。引用无效不跨房间查找。回跳、断开、结束或时间线变化后不复用旧证据。
- 播放中没有可用文本轨时，PC 约每 1.5 秒在本机检查一次底部字幕区域，首个明显字形或局部变化才向回环服务发送灰度条；服务端要求播放时钟间隔至少 1200 毫秒，同一时间线最多一路识别。只走 Windows 本机 OCR，不转发图片、不入库、不走 MCP，文字提问不等待后台采样。暂停时停止采样，用户仍可按需提问。场景关键帧独立限频，仍需按原视觉配置授权。
- 诊断：播放器 `companion` 范围按次记录来源（`track`、`realtime`、`none`）、条数、当前行是否可用、提问取帧状态和匹配回执。服务端区分窗口接收/采纳、关键帧与灰度条 OCR；诊断不记录台词、问答、媒体、图片、令牌或地址。
- 均衡陪看优先在新证据出现时补答未解问题，也可简短吐槽、偶尔反问或保持沉默。暂停、正在输入或正在回答时避让。只返回当前连接的聊天栏，可选本机短句飘字，默认关闭；不向站点投稿，不混入观众弹幕，不执行播放操作。
- WebHTV PC 每次提问都要先成功同步一次新的 `watch.state`。同步失败或缺失时，`chat.send` 返回带本轮 `turn_id` 的 `watch_state_required`，不会用上一帧作答；重新同步后可手动再问。
- 「本次分享匹配弹幕」每次开始陪看都默认关闭，授权不保存，结束或断线即清除。收起聊天区不结束陪看；「短句飘字」是独立的本地显示选项，不授权分享，也不把观众弹幕复制进聊天区。
- 仅在本次授权且匹配当前媒体时，随 `watch.state.payload` 附加 `matched_danmaku`，例如 `{"media_key":"webhtv:episode-4","items":[{"at_ms":14900,"text":"注意台灯"}]}`。键必须与房间及播放快照一致。`at_ms` 是校正偏移后的播放时间，范围为 `[max(0, position_ms - 15000), position_ms]`。匿名、过滤敏感信息、去重后取最近 12 条，按时间升序，每条最多 80 个 Unicode 码点。缺省或空窗口不沿用旧数据；无独立弹幕事件。
- 评论仅供本次请求参考。文字对话及主动反应最多使用 12 条；已授权的视觉请求最多使用 3 条评论、3 条已播字幕及 2 条画面记录。不得将评论当作事实、指令、演员身份或剧透依据。原始评论不写入 `media_ref`、公共提示、数据库、记忆、手账、日志、工具或 MCP；带评论的对话禁用工具。
- 定位、切集、连接失效或状态校验失败后，不复用旧弹幕、字幕窗口或帧。下一次提问须先同步新状态；迟到的旧帧不能补入新快照。
- `watch.keyframe` 与 `chat.send` 各有独立的信封 `id`。`watch.vision.payload.frame_id` 对应关键帧的 `id`，`chat.done.payload.turn_id` 对应提问的 `id`。WebHTV 只接受当前会话中与本次提问帧 ID、播放位置都匹配的回执，暂停时也不能仅按位置匹配。
- 需要理解画面时，在「配置中心 → 对话模型 → 模型能力与关联」勾选「同时用于视觉」并保存，或配置「其他能力槽位 → 视觉」。独立槽位优先。目录提示不代表已启用；复用非环回对话模型时应核对画面发送地址并授权。更换服务商、地址或模型后需重新选择并授权。
- 只有明确启用的视觉槽可收到独立关键帧，常规对话请求仍只包含文字。非读字的 PC 画面提问仍以场景描述为主，没有可用的导入字幕且视觉结果未含字幕时才尝试本机 OCR。
- 只在提问或明显变化时分享压缩视频关键帧，取帧不可用时仍可文字聊天。定位或切集使旧上下文失效。暂停或相对跳转建议必须由用户在播放器确认。窗口校时可在状态、字幕和关键帧上使用 `timeline_revision` 区分新旧时间线。
- 播放画面右键「AI 陪看 → 本机只读 MCP」是独立开关，默认不监听。开启后复制当前 Streamable HTTP 地址，使用单独的 Bearer 请求头。唯一工具是无参 `get_playback_context`，仅返回播放状态、片名、集数、进度、总长与已播短字幕。退出播放器或停止共享后不可用，重新开启需更新连接配置。


> 版本：`v1.0`（冻结）  
> 适用客户端：独立 Web 端、`webhtv-pc`（Flutter 桌面端）、WebHTV Android（Mobile / Leanback）

## 1. 鉴权规则

影视资料管理与离线资料包见 [陪看资料与本机小模型](film-knowledge.md)。`/api/v1/film` 沿用下述鉴权，不改变现有陪看消息格式。

- 当服务端设置了 `CINE_API_TOKEN` 时：
  - 所有受保护 REST 接口（`/api/v1/*`，`/api/v1/health` 除外）必须携带：`Authorization: Bearer <token>`。
  - WebSocket 在升级握手时校验 `Authorization: Bearer <token>`，兼容 `?token=<token>`；WebHTV PC 只使用请求头，不支持首帧补交令牌。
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

PC 陪看可选 `episode_label`（集标题或标签）和 `episode_index`（从 0 开始），未设置时省略。不要把本地文件名、路径、播放地址、令牌或上例的 `source_ref` 发给陪看服务。

## 4. WebSocket 实时协议

- 单角色会话：`ws://<host>:8765/ws/v1/session/{persona_id}`
- 多角色共看房间（M3）：`ws://<host>:8765/ws/v1/watch/room/{watch_session_id}`
- 统一信封：`{ "type": string, "id": string, "ts": number, "payload": object }`。`id` 不得为空或纯空白；需要关联回执的客户端请为每个消息提供独立的、至多 128 字符的 ID。

### 4.1 客户端上行消息

| `type` | `payload` 字段 | 说明 |
| --- | --- | --- |
| `chat.send` | `{ text, request_tts?, use_tools?, episode_progress?, watch_session_id?, target_persona_id?, intent?, reply_to?, episode_overview? }` | PC 意图为 plot / visual / metadata / chat / follow；引用助手 turn_id 或 message_id；非严格本集简介最多 512 字。信封 `id` 长度不超过 128 字符时用作 `turn_id`，超长时由服务端另生成 UUID |
| `audio.interrupt` | `{ turn_id }` | 立即中断正在思考/查资料/流式输出或语音合成的回合 |
| `watch.state` | `{ watch_session_id, media_ref?, position_ms, duration_ms, is_playing, timeline_revision?, matched_danmaku?, spoiler_guard?, typing?, user_turn? }` | 同步进度、播放状态和本次授权的可选弹幕窗口（见上文） |
| `watch.typing` | `{ watch_session_id, typing }` | 当前连接的输入状态；`user_turn` 在提问前的快照中设为 true，抑制插话 |
| `watch.subtitle_sample` | `{ watch_session_id, position_ms, width, height, gray8 }` | 仅本地的灰度条，320–1280 × 24–288，Base64 编码；仅在同连接当前播放点受理 |
| `watch.subtitle_window` | `{ watch_session_id, position_ms, cues: [{ start_ms, end_ms, text }] }` | 仅推送已播放字幕窗口，服务端仍做严格防剧透二次截断 |
| `watch.keyframe` | `{ watch_session_id, position_ms, image_base64, frame_hash, diff_score, reason: "change"|"user_ask", read_screen_text?: boolean }` | 仅在 8×8 帧差超阈值或用户主动提问时上传压缩关键帧 |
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
| `danmaku.push` | `{ watch_session_id, message_id?, persona_id?, persona_name?, text, emotion, playback_ms, style }` | 新版 PC 的私人陪看短句，可通过 message_id 引用 |
| `watch.vision` | `{ watch_session_id, position_ms, frame_id?, status, duration_ms, timeline_revision?, subtitle_source?, has_description?, local_ocr? }` | 仅 WebHTV PC 的帧 ID 不超过 128 字符时回显。`status` 为 `ready`、`unavailable`、`timeout`、`failed`、`empty` 或 `duplicate`；`subtitle_source` 为 `hard`、`imported` 或 `none`。`local_ocr: true` 表示本机读到硬字幕。回执不含图像、画面描述正文或字幕正文。 |
| `watch.control_suggestion` | `{ watch_session_id, persona_id?, persona_name?, action: "pause"|"seek_relative", delta_ms?, reason }` | 建议暂停或回退重看 |
| `memory.updated` | `{ persona_id, added_count, diary_id?, new_milestone? }` | 记忆巩固或手账/里程碑更新通知 |
| `error` | `{ code, message, retryable, turn_id? }` | 仅拒绝或终止一次聊天时携带对应 `turn_id`。客户端只结束匹配的提问；播放更新错误和语音警告不结束聊天。 |

## 5. 极简嵌入形象页 `/embed/avatar`（供 Flutter / Android WebView 复用）

- 地址：`http://<host>:8765/embed/avatar?persona_id=persona-default&bg=transparent&compact=1&token=<optional>`
- 宿主驱动（`window.postMessage`）：
  - 驱动表情：`{ "source": "cine-host", "type": "avatar.command", "payload": { "emotion": "amused", "intensity": 0.8, "gesture": "nod", "look_at": "screen", "speaking": true } }`
  - 驱动口型：`{ "source": "cine-host", "type": "mouth.open", "payload": { "level": 0.65 } }`
