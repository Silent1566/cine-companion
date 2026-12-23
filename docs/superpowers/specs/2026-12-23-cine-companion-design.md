# CineCompanion（影伴）系统架构设计规格说明书

> **版本**：v1.0-draft  
> **日期**：2026-12-23  
> **仓库路径**：`C:\Users\Maple\orca\workspaces\cine-companion`  
> **目标形态**：独立影视养成伴侣服务（PC 本地直跑 + Docker 容器部署），通过统一 `v1` API 后期接入 `webhtv-pc`（Flutter）与 WebHTV Android 端。

---

## 1. 产品定位与范围边界

### 1.1 核心目标
构建一个**可独立运行、可长期养成、可跨端接入**的影视系 AI 伴侣系统，将以下能力融合在一个清晰的服务内核与独立交互端中：

1. **日常陪伴与实时互动**：文字 + 实时语音（支持随时打断）+ 虚拟形象（统一表情/口型协议，内置开源模型开箱即用，支持导入 Live2D 与 VRM 3D）。
2. **防剧透陪伴观影**：在独立端支持「内置本地放映室（视频 + 字幕）」与「屏幕/窗口画面捕获」双模式；通过严格的时间码字幕截断与画面帧差抽样，实现低成本、不剧透、可弹幕吐槽且不打扰关键对白的陪看体验。
3. **影视推荐、剧集讨论、点评与打分**：接入 TMDB / 豆瓣等真实影视元数据与外部评分（预留 MCP 扩展），结合用户的品味画像与已看记录做个性化推荐、分集防剧透讨论以及“用户 vs 伴侣 vs 豆瓣/TMDB”评分对比。
4. **记忆驱动的自然养成（点点滴滴）**：以四层记忆模型为核心，自动沉淀日常片段、共同观影手账、剧情猜测与吐槽、个人品味与雷点，通过真实互动里程碑自然演化关系亲近度与说话风格，并提供轻量的「共同回忆墙 + 品味画像 + 关系时间线」。
5. **个人自托管 + 多伴侣角色**：单人自托管部署（Bearer Token 鉴权），支持创建和切换多个不同性格/影评口味的伴侣角色，并在 M3 支持多角色同房间陪看。

### 1.2 明确的非目标（首版不做）
- 不建设多租户账号注册、计费、社交广场或云端多用户同步。
- 不强依赖本机独立 GPU 跑大型离线模型（兼容本地 Ollama/vLLM，但默认假设零 GPU 即可通过 OpenAI 兼容 API 流畅运行）。
- 本阶段不直接修改 `webhtv-pc` 或 WebHTV Android 端源码；本仓库负责定义并冻结标准 `v1` 接入协议，供后续两端按契约集成。
- 不内置任何商业闭源且无开源授权的 Live2D 模型文件或受版权保护的影视资源。

---

## 2. 总体架构与技术栈

### 2.1 分层架构图

```text
+--------------------------------------------------------------------------+
|  客户端层（全部复用同一套 v1 REST + WebSocket 契约）                         |
|  [1] 独立 Web/桌面伴侣端 (React + TS + Three-VRM + Live2D + Audio/VAD)     |
|  [2] 后期接入: webhtv-pc (Flutter 桌面端播放器 & 字幕/TMDB/评分桥接)        |
|  [3] 后期接入: WebHTV Android (Mobile / Leanback 播放器 & 可选 WebView)    |
+-----------------------------------+--------------------------------------+
                                    | HTTP REST (JSON) + WebSocket (双向流)
                                    v
+--------------------------------------------------------------------------+
|  CineCompanion Core Service (Python 3.12 + FastAPI + Uvicorn)            |
|                                                                          |
|  [Gateway & Auth]  Bearer Token / 本地回环免密 / 静态前端托管 / 健康检查    |
|  [Persona & Chat]  人设编排 / 上下文组装 / 关系阶段语气注入 / 流式对话      |
|  [Memory & Growth] 四层记忆检索(FTS5+向量) / 异步巩固器 / 观影手账 / 羁绊  |
|  [Watch Engine]    防剧透时间码闸门 / 关键帧视觉分析 / 主动插话调度器       |
|  [Cine Tools]      TMDB / 豆瓣适配器 / 评分对比 / 推荐引擎 / MCP Client    |
|  [Voice & Avatar]  可插拔 STT & TTS / 语音打断 / 语义表情与口型指令生成    |
|  [Model Router]    按槽位路由 (chat / vision / memory / embedding)        |
+-----------------------------------+--------------------------------------+
                                    |
                                    v
+--------------------------------------------------------------------------+
|  本地持久化目录 (/data 或 ./data)                                          |
|  - cine_companion.db (SQLite WAL + FTS5 + 向量 BLOB)                      |
|  - assets/avatars/   (内置与用户导入的 VRM / Live2D 模型包)                |
|  - assets/snapshots/ (观影手账留存的低分辨率纪念帧)                        |
|  - config.json       (非敏感运行配置；敏感 API Key 可走环境变量或本地加密)  |
+--------------------------------------------------------------------------+
```

### 2.2 关键技术选型与约束
- **Python 运行时**：锁定 `Python 3.12`（`pyproject.toml` 声明 `>=3.12,<3.14`，Docker 基镜像 `python:3.12-slim`，PC 本地使用 `uv` 自动管理环境），规避 Python 3.14 生态中部分语音/科学计算包缺少预编译 wheel 的风险。
- **Web 框架**：`FastAPI` + `Uvicorn` + `Pydantic v2` + `httpx`。
- **存储与检索**：单文件 `SQLite`（开启 WAL 模式与外键约束）+ 内置 `FTS5` 中文分词友好的全文检索（采用字符级 trigram/双字切分索引列）+ 纯 Python/NumPy 余弦相似度向量重排。零外置数据库、零 C++ 扩展编译依赖，在个人自托管数万条记忆规模下查询延迟 `< 10ms`。
- **模型协议**：统一使用 OpenAI Chat Completions & Embeddings 兼容协议（`openai` 官方 Python SDK 或 `httpx` 直连），同时原生兼容本地 `Ollama`（`http://127.0.0.1:11434/v1`）与 `vLLM`。
- **语音管线**：
  - TTS 默认使用 `edge-tts`（零 API Key 开箱即用，中文自然度高），通过统一 `TTSProvider` 接口可插拔切换 `openai_tts`、`fish_audio`、`gpt_sovits`、`cosyvoice`。
  - STT 默认支持前端浏览器 Web Speech API（零后端成本），后端通过统一 `STTProvider` 接口支持 `openai_whisper`（兼容任意 OpenAI STT 端点）及可选本地 `faster-whisper`。
- **前端技术栈**：`React 19` + `TypeScript` + `Vite` + `Tailwind CSS` + `Zustand` + `three` / `@pixiv/three-vrm` + Live2D 渲染适配器。构建产物输出至 `backend/static/`，生产模式和 Docker 由 FastAPI 单端口托管。

### 2.3 仓库目录规划

```text
cine-companion/
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py                  # FastAPI 入口、生命周期、静态资源挂载
│   │   ├── config.py                # 环境变量与本地配置加载
│   │   ├── auth.py                  # Bearer Token 与本地回环鉴权
│   │   ├── db/
│   │   │   ├── database.py          # SQLite 连接管理、WAL、迁移执行
│   │   │   └── migrations/          # 增量 SQL 迁移脚本
│   │   ├── schemas/                 # Pydantic 跨端请求/响应/WS 信封模型
│   │   ├── llm/
│   │   │   ├── router.py            # 按槽位(chat/vision/memory/embedding)路由
│   │   │   └── openai_client.py     # OpenAI/Ollama 兼容异步流式客户端
│   │   ├── memory/
│   │   │   ├── store.py             # 四层记忆 CRUD 与 FTS5+向量混合召回
│   │   │   ├── growth.py            # 关系阶段计算与里程碑判定
│   │   │   └── consolidator.py      # 异步记忆提炼、冲突合并、观影手账生成
│   │   ├── watch/
│   │   │   ├── spoiler_guard.py     # 时间码字幕截断与防剧透约束构造
│   │   │   ├── session.py           # 陪看会话状态机与画面摘要维护
│   │   │   └── proactive.py         # 主动插话/弹幕触发调度器
│   │   ├── cine/
│   │   │   ├── models.py            # MediaRef 统一媒体身份(对齐 webhtv-pc)
│   │   │   ├── tmdb_adapter.py      # TMDB 搜索/详情/分集/评分
│   │   │   ├── douban_adapter.py    # 豆瓣公开聚合/榜单/短评检索
│   │   │   ├── recommender.py       # 结合品味画像的推荐与反馈闭环
│   │   │   └── mcp_bridge.py        # M3 外部 MCP Server 工具挂载桥
│   │   ├── voice/
│   │   │   ├── base.py              # TTSProvider / STTProvider 抽象
│   │   │   ├── edge_tts_provider.py # 默认开箱 Edge-TTS
│   │   │   ├── openai_audio.py      # OpenAI 兼容 TTS/STT
│   │   │   └── custom_http_tts.py   # GPT-SoVITS / CosyVoice / Fish Audio 适配
│   │   ├── avatar/
│   │   │   ├── director.py          # 从回复文本与情感提取统一 AvatarCommand
│   │   │   └── assets.py            # VRM / Live2D 资产包校验与安全存储
│   │   ├── chat/
│   │   │   └── orchestrator.py      # 对话主编排(记忆召回+工具+防剧透+语音+形象)
│   │   └── api/
│   │       ├── rest_personas.py     # 伴侣角色与关系里程碑
│   │       ├── rest_memories.py     # 记忆、观影手账、回忆墙、品味画像
│   │       ├── rest_cine.py         # 检索、推荐、片单、个人与伴侣打分
│   │       ├── rest_config.py       # 模型槽位、语音与形象资产管理
│   │       └── ws_session.py        # 统一实时双工 WebSocket 端点
│   └── tests/                       # pytest 单元测试与集成测试
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   └── src/
│       ├── api/                     # REST & WS 客户端（同步沉淀跨端契约）
│       ├── stores/                  # Zustand 状态（角色、会话、陪看、设置）
│       ├── avatar/                  # 统一 AvatarStage、VRMRenderer、Live2DRenderer
│       ├── voice/                   # AudioPlayer、口型电平分析、Web Speech / VAD
│       ├── watch/                   # 本地放映室、SRT/ASS 解析、getDisplayMedia 抓屏+帧差
│       └── pages/                   # 陪伴主舞台、陪看影院、推荐与片单、回忆墙、设置
├── docs/
│   └── superpowers/
│       ├── specs/
│       └── plans/
├── scripts/
│   ├── start.ps1                    # Windows 一键本地启动
│   └── start.sh                     # macOS/Linux 一键本地启动
├── Dockerfile
├── docker-compose.yml
└── README.md
```

---

## 3. 四层记忆与自然养成引擎设计

### 3.1 养成理念：记忆驱动，而非生硬数值
伴侣“越来越像一起看过很多片的老搭子”，来源于三个真实机制：
1. **记得具体瞬间**：记得你们上次看某部悬疑剧时你猜错了凶手、记得你讨厌强行降智的感情线、记得你半夜看完结局哭惨了。
2. **品味动态校准**：随着你打分和反馈（喜欢/雷点），伴侣能准确知道你给 8 分的含金量，并在推荐和影评讨论中主动用你的参照系（“比你上次打 9 分的那部节奏更快”）。
3. **关系自然递进**：系统统计真实互动里程碑（累计陪看分钟数、完播作品数、沉淀的有效记忆条数、里程碑事件），将关系阶段分为 4 个自然阶段：
   - `acquaintance`（初识同好）：礼貌热情、主动了解你的观影口味；
   - `watch_buddy`（固定搭子，累计 ≥ 3 部完播或 ≥ 180 分钟陪看 + ≥ 15 条记忆）：开始记住你的常用梗与雷点、吐槽更自然；
   - `close_friend`（默契老友，累计 ≥ 10 部完播或 ≥ 600 分钟陪看 + ≥ 50 条记忆）：可按你习惯的昵称称呼、会主动翻旧账对比老片、拿捏你的静默与吐槽节奏；
   - `soulmate_critic`（灵魂影伴，累计 ≥ 25 部完播或 ≥ 1500 分钟陪看 + ≥ 120 条记忆）：形成稳定专属默契、共同回忆墙丰富、能从细微台词联想到你们以前一起看过的桥段。

### 3.2 核心数据库 Schema（SQLite）

- `personas`：伴侣角色表（`id`, `name`, `tagline`, `system_persona`, `speaking_style`, `watch_chattiness` [`quiet|balanced|chatty`], `user_nickname`, `avatar_asset_id`, `tts_voice`, `bond_stage`, `total_watch_minutes`, `completed_titles_count`, `created_at`, `updated_at`）。
- `messages`：对话历史表（`id`, `persona_id`, `session_id`, `watch_session_id`, `role` [`user|assistant|system|danmaku`], `content`, `emotion`, `playback_ms`, `created_at`）。
- `memories`：长期记忆主表（`id`, `persona_id`, `kind` [`episodic|preference|disliked|fact|inside_joke|prediction`], `summary`, `detail`, `media_ref_key`, `importance` [1..5], `embedding_json`, `source_session_id`, `created_at`, `last_recalled_at`, `recall_count`, `superseded_by`）。
- `memories_fts`：SQLite FTS5 虚表，对 `summary`、`detail`、`search_tokens`（双字切分）建立全文索引。
- `watch_sessions`：陪看会话表（`id`, `persona_id`, `client_type` [`web_local|web_capture|webhtv_pc|webhtv_android`], `media_ref_json`, `status` [`active|paused|completed|abandoned`], `max_position_ms`, `duration_watched_ms`, `proactive_mode`, `started_at`, `ended_at`）。
- `watch_diaries`：观影手账/共同回忆卡（`id`, `persona_id`, `watch_session_id`, `media_ref_json`, `title`, `episode_label`, `watched_date`, `summary`, `highlights_json`, `user_rating`, `companion_rating`, `companion_review`, `snapshot_path`, `created_at`）。
- `media_items`：本地影视缓存与个人片单状态（`media_key`, `tmdb_id`, `imdb_id`, `douban_id`, `media_type`, `title`, `year`, `poster_url`, `genres_json`, `external_ratings_json`, `watch_status` [`none|watchlist|watching|watched|dropped`], `updated_at`）。
- `user_ratings`：用户与伴侣的打分与点评记录（`id`, `persona_id`, `media_key`, `season`, `episode`, `user_score` [0..10], `user_note`, `companion_score` [0..10], `companion_note`, `created_at`, `updated_at`）。
- `taste_traits`：提炼后的结构化品味画像（`id`, `persona_id`, `category` [`genre_like|genre_dislike|creator_like|trope_dislike|pacing_pref|mood_pref`], `label`, `confidence` [0..1], `evidence_count`, `updated_at`）。
- `bond_milestones`：羁绊里程碑（`id`, `persona_id`, `code`, `title`, `description`, `related_diary_id`, `achieved_at`）。
- `avatar_assets`：虚拟形象资产记录（`id`, `name`, `format` [`vrm|live2d|builtin_procedural`], `entry_path`, `thumbnail_path`, `expression_map_json`, `is_builtin`, `created_at`）。
- `provider_configs`：模型槽位与语音配置（`slot` [`chat|vision|memory|embedding|tts|stt|tmdb|douban`], `provider`, `base_url`, `model`, `api_key_ref`, `options_json`, `updated_at`）。

### 3.3 混合召回与异步巩固流
1. **召回打分公式**：每次用户发言或进入陪看，对 `memories` 执行 `FTS5 关键词召回` + `可选 Embedding 余弦相似度` + `时间衰减 & 重要度加权` + `当前剧集 media_ref_key 强加权`，取 Top-8 活跃记忆（过滤 `superseded_by IS NOT NULL`）和 Top-10 高置信度 `taste_traits` 注入上下文。
2. **异步巩固（Consolidation Worker）**：
   - 触发条件：日常会话连续 12 轮未巩固、用户切换会话、或一次 `watch_session` 标记为结束/暂停超 10 分钟。
   - 执行动作：调用 `memory` 槽位模型输出严格 JSON（新增记忆列表、需覆盖/修正的旧记忆 ID、品味特征增量、若为观影会话则额外生成 `watch_diary` 摘要与伴侣短评打分）。
   - 用户可控性：前端「共同回忆墙」允许用户查看、编辑或删除任意单条记忆与手账，杜绝错误记忆长期污染。

---

## 4. 防剧透陪看引擎（Watch-Together Engine）

### 4.1 统一观影事件流（三端同源）
无论来源是「独立端内置本地放映室」、「独立端屏幕/窗口捕获」，还是未来的「`webhtv-pc` / WebHTV Android」，服务端只认三类标准上行信号：
1. `playback.state`：`media_ref`、`position_ms`、`duration_ms`、`is_playing`、`playback_rate`、`episode_label`。
2. `subtitle.window`：客户端在本地或服务端截断后的台词窗口（默认最近 90 秒内的字幕条目，每条带 `start_ms`、`end_ms`、`text`）。
3. `frame.keyframe`：经过客户端感知哈希过滤后的关键帧 JPEG（长边 ≤ 640px，quality 0.72），附带 `position_ms`、`frame_hash` 与 `diff_score`。

### 4.2 防剧透闸门（Spoiler Guard）硬约束
- **服务端硬过滤**：即便本地放映室上传了完整 `.srt/.ass` 文件，服务端在任何查询与 Prompt 拼接中只读取 `end_ms <= session.max_position_ms + 1500` 的台词；未播台词绝不进入模型上下文。
- **进度记忆锁定**：如果用户在第 4 集 22:10 暂停提问“他是不是反派？”，System Prompt 明确锁定当前已知进度为 `S01E04 22:10`，强制指令：**“严禁提及、暗示或剧透任何超出当前进度的剧情发展；若伴侣知识库中包含后续剧透，必须站在当前进度与用户一起推理猜测。”**
- **防剧透讨论模式**：在非播放态的剧集讨论页，用户同样可以勾选“我看到第几集”，复用同一套防剧透约束。

### 4.3 帧差抽帧与主动插话调度
- **客户端抽帧算法**：每隔 2 秒采样一帧缩略图计算 8×8 灰度均值哈希（64-bit aHash）；仅当与上一张已上传帧的汉明距离 `>= 12` 且距上次上传 `>= 8 秒`（或用户主动提问时强制抓 1 帧）才推送 `frame.keyframe`，大幅节省多模态 Token 消耗。
- **主动插话调度器（Proactive Scheduler）**：
  - 三档可随时一键切换：`quiet`（仅被动回答，绝不主动插话）、`balanced`（默认：冷却 ≥ 75 秒，仅在画面突变或高能台词且当前非密集对白时发轻量弹幕或短叹）、`chatty`（冷却 ≥ 30 秒，积极发弹幕吐槽）。
  - **对白避让规则**：若最近 4 秒内连续出现高密度字幕台词，主动语音插话自动降级为静音弹幕或推迟到台词间隙，避免“压台词吵人”。

---

## 5. 影视知识、推荐与打分工具层（Cine Tools）

### 5.1 统一媒体身份模型 `MediaRef`（精准对齐 `webhtv-pc`）
为保证后期接入 `webhtv-pc`（`TmdbIdentityService`、`DetailRatingService`、`RecommendationWatchStore`）与 Android 端零摩擦映射，全系统统一采用如下 `MediaRef` 结构：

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
  "source_ref": {
    "site_key": "optional-webhtv-site",
    "vod_id": "optional-vod-id"
  }
}
```

### 5.2 工具与推荐闭环
- **元数据与评分聚合**：支持并行查询 TMDB（需用户可选填写免费 API Key）与豆瓣公开搜索/榜单信息；任意单源失败优雅降级，不阻断对话；支持客户端直接透传已有 `external_ratings`（`webhtv-pc` 已有豆瓣/IMDb 评分，接入后可直接喂给伴侣避免重复查）。
- **个性化推荐管线**：用户说“今晚想看一部节奏紧凑、别太压抑的悬疑片”时，工具层组装「候选池（TMDB/豆瓣查询 + 过滤 `watched`/`dropped`）」+「用户 `taste_traits` 与近期高分/低分片单」交给对话模型生成 3~5 部结构化推荐卡（含推荐理由、与过往高分片的对比、潜在雷点提示）。
- **打分与点评系统**：支持对单部作品或单集打分（0~10 分，0.5 步进）并记录短评；伴侣会根据自身人设和已看进度给出独立打分与点评，形成“你的打分 vs 伴侣打分 vs 豆瓣/TMDB”三方对照视图，并自动反哺 `taste_traits`。
- **MCP 扩展桥（M3）**：提供标准 MCP Client 配置表，允许用户外挂 `openplayx/mcp-douban`、`cyanheads/tmdb-mcp-server`、`kud/mcp-trakt` 等外部 MCP Server，将外部工具自动暴露给对话编排器。

---

## 6. 实时语音与统一虚拟形象驱动

### 6.1 可插拔实时语音管线
- **TTS 输出**：回复文本按句号/问号/感叹号分句流式送入 `TTSProvider`，逐句回传音频分片（MP3/WAV Base64 或二进制帧）与句索引；默认 `edge-tts` 开箱即用，配置页可一键切换 OpenAI TTS / Fish Audio / GPT-SoVITS / CosyVoice。
- **STT 输入**：前端支持按键说话（PTT）与静音检测（VAD）连续通话；默认采用浏览器 Web Speech API（免配置），也可切换发送录音块到后端 `/api/v1/voice/transcribe`（走 OpenAI Whisper API 或可选本地 `faster-whisper`）。
- **打断机制**：用户开始说话或点击打断时，客户端立即停止本地 AudioContext 播放队列并发送 `audio.interrupt` 事件，服务端取消当前 LLM 流与剩余句子的 TTS 合成任务。

### 6.2 统一虚拟形象驱动协议（Avatar Driver）
后端完全不关心前端渲染的是 VRM 还是 Live2D，所有回复与反应统一通过 `AvatarCommand` 驱动：

```json
{
  "emotion": "amused",
  "intensity": 0.75,
  "gesture": "nod",
  "look_at": "screen",
  "speaking": true
}
```

- 标准情感枚举：`neutral`、`happy`、`amused`、`surprised`、`thinking`、`touched`、`annoyed`、`sleepy`。
- 前端 `AvatarStage` 封装统一渲染接口：
  1. **内置开箱形象**：自带一个轻量、零外部网络依赖、免版权风险的开源 3D 伴侣形象（并支持一键切换任意开源 VRM 模型文件），确保离线/内网 Docker 启动也能立刻看到带表情、眨眼和口型同步的伴侣。
  2. **VRM 3D 渲染器**：基于 `three` + `@pixiv/three-vrm`，支持自动映射 VRM BlendShape（喜怒哀乐、眨眼、元音口型 `aa/ih/ou`）与基础待机呼吸动作。
  3. **Live2D 渲染器**：支持用户上传打包好的 `.zip`（含 `.model3.json`、纹理与动作配置），并提供可视化表情映射表将标准情感枚举绑定到模型自身的 Expression / Motion。

---

## 7. 跨端 `v1` 协议契约（面向独立端、`webhtv-pc` 与 Android）

### 7.1 鉴权规则
- 默认配置环境变量 `CINE_API_TOKEN`：当非空时，所有 `/api/v1/*` 与 `/ws/v1/*` 请求必须携带 `Authorization: Bearer <token>`（WebSocket 支持首帧鉴权或 `?token=` 查询参数）。
- 本机开发/PC 仅监听 `127.0.0.1` 且未设置 `CINE_API_TOKEN` 时自动进入本地直连免密模式；监听 `0.0.0.0`（如 Docker 对外暴露）时若未设 Token 则启动日志强警告并提示配置。

### 7.2 REST 端点总览（`/api/v1`）
| 分组 | 方法与路径 | 说明 |
| --- | --- | --- |
| 系统 | `GET /api/v1/health` | 健康检查、版本号、已就绪模型与语音能力 |
| 角色 | `GET/POST /api/v1/personas`, `PATCH/DELETE /api/v1/personas/{id}` | 伴侣列表、新建、编辑人设/口癖/陪看档位/形象/音色 |
| 养成 | `GET /api/v1/personas/{id}/bond` | 关系阶段、累计时长/部数、里程碑列表、品味画像 |
| 记忆 | `GET/POST /api/v1/personas/{id}/memories`, `PATCH/DELETE /api/v1/memories/{id}` | 长期记忆检索、手动添加、编辑、删除 |
| 手账 | `GET/PATCH/DELETE /api/v1/personas/{id}/diaries` | 观影手账（共同回忆墙）查询与修订 |
| 影视 | `GET /api/v1/cine/search`, `POST /api/v1/cine/recommend` | 影视搜索与结合品味画像的个性化推荐 |
| 片单与打分 | `GET/PUT /api/v1/cine/media/{media_key}`, `POST /api/v1/cine/ratings` | 更新已看/想看/弃剧状态、提交用户打分并触发伴侣打分点评 |
| 陪看会话 | `POST /api/v1/watch/sessions`, `POST /api/v1/watch/sessions/{id}/end` | 创建陪看会话（可传入完整本地字幕供服务端防剧透索引）、结束并触发手账巩固 |
| 语音与形象 | `POST /api/v1/voice/transcribe`, `POST /api/v1/voice/tts`, `GET/POST /api/v1/avatars` | 语音转写、单句语音合成、上传/切换 VRM 或 Live2D 形象包 |
| 配置 | `GET/PUT /api/v1/config/providers` | 配置 `chat`/`vision`/`memory`/`embedding`/`tts`/`stt`/`tmdb` 槽位（返回脱敏 Key） |

### 7.3 WebSocket 信封规范（`/ws/v1/session/{persona_id}`）
所有消息均为 JSON：`{ "type": string, "id": string, "ts": number, "payload": object }`。
- **客户端上行**：
  - `chat.send`：`{ text, watch_session_id?, episode_progress?, request_tts?: bool }`
  - `audio.interrupt`：`{ turn_id }`
  - `watch.state`：`{ watch_session_id, media_ref, position_ms, duration_ms, is_playing }`
  - `watch.subtitle_window`：`{ watch_session_id, position_ms, cues: [{ start_ms, end_ms, text }] }`
  - `watch.keyframe`：`{ watch_session_id, position_ms, image_base64, frame_hash, diff_score, reason: "change"|"user_ask" }`
  - `watch.proactive_mode`：`{ watch_session_id, mode: "quiet"|"balanced"|"chatty" }`
- **服务端下行**：
  - `chat.delta`：`{ turn_id, delta }`
  - `chat.done`：`{ turn_id, full_text, emotion, media_cards?: [], rating_card?: {} }`
  - `danmaku.push`：`{ watch_session_id, text, emotion, playback_ms, style }`
  - `avatar.command`：`{ turn_id?, emotion, intensity, gesture, look_at, speaking }`
  - `voice.chunk`：`{ turn_id, seq, format: "mp3"|"wav", audio_base64, text }`
  - `watch.control_suggestion`：`{ watch_session_id, action: "pause"|"seek_relative", delta_ms?: number, reason }`
  - `memory.updated`：`{ persona_id, added_count, diary_id?, new_milestone? }`
  - `error`：`{ code, message, retryable }`

### 7.4 后期接入 `webhtv-pc` 与 Android 的对接映射
| 宿主端已有能力 | 映射到的 CineCompanion `v1` 字段/事件 |
| --- | --- |
| `webhtv-pc`: `TmdbIdentityService` 匹配结果 | `MediaRef` (`tmdb_id`, `media_type`, `title`, `year`, `source_ref`) |
| `webhtv-pc`: `DetailRatingService` 豆瓣/IMDb 分 | `media_items.external_ratings_json` 透传 |
| `webhtv-pc`: `SubtitleTranslationSession` (`SrtDocument` + `positionMs`) | `watch.subtitle_window`（只推送 `end_ms <= positionMs` 的最近窗口） |
| `webhtv-pc`: `RecommendationWatchStore` 已看标记 | `PUT /api/v1/cine/media/{media_key}` 同步 `watch_status=watched` |
| Android 端播放器 (`PlayerManager` + 字幕轨) | 同上 `watch.state` + `watch.subtitle_window`，悬浮窗或侧边栏可复用 `/embed/avatar` 轻网页渲染形象 |

---

## 8. 运行与部署设计（PC 直跑 + Docker 容器）

1. **PC 本地直跑**：
   - `scripts/start.ps1`（Windows）与 `scripts/start.sh`（macOS/Linux）：自动检测 `uv` 与 `pnpm`，初始化虚拟环境、若前端产物不存在则自动构建，随后在 `http://127.0.0.1:8765` 启动服务并打开默认浏览器。
   - 数据目录默认位于项目内 `./data`（可通过 `CINE_DATA_DIR` 覆盖），迁移或备份只需打包单个文件夹。
2. **Docker 容器部署**：
   - 多阶段 `Dockerfile`：Stage 1 用 `node:22-alpine` + `pnpm` 构建前端静态资源；Stage 2 用 `python:3.12-slim` + `uv` 安装后端依赖并复制静态产物。
   - `docker-compose.yml`：暴露 `8765:8765`，挂载 `./data:/data`，支持 `.env` 配置 `CINE_API_TOKEN` 及默认模型 API Key/BaseURL。

---

## 9. 分阶段里程碑与验收标准

| 里程碑 | 交付范围 | 验收标准 |
| --- | --- | --- |
| **M1：核心底座 + 养成记忆 + 影视工具 + 语音形象基础版** | 后端骨架、SQLite 迁移、OpenAI/Ollama 模型路由、四层记忆与异步巩固、羁绊阶段与里程碑、TMDB/豆瓣搜索推荐与打分、Edge-TTS + 可插拔语音接口、React 前端（日常聊天 + 内置开源 3D 形象 + VRM/Live2D 导入器 + 回忆墙与品味画像 + 配置中心）、PC 启动脚本与 Docker 镜像 | 1. 后端 pytest 全部通过，前端类型检查与构建通过；2. PC 直跑与 Docker 容器均可启动访问；3. 可新建/切换伴侣、文字/语音聊天、查剧/推荐/打分、自动沉淀并修改记忆与品味画像、导入自定义 VRM/Live2D 形象。 |
| **M2：防剧透陪看 + 实时语音打断 + 观影手账** | 内置本地放映室（视频 + SRT/ASS 字幕）、桌面/窗口捕获（`getDisplayMedia` + 8×8 帧差抽帧）、服务端防剧透闸门、主动插话调度与弹幕层、完播自动生成观影手账与回忆卡、实时 VAD 语音打断 | 1. 加载带完整字幕的视频在 10:00 提问，上下文严格不包含 10:02 之后字幕；2. 窗口捕获仅在画面明显变化时上传关键帧；3. `quiet/balanced/chatty` 切换即时生效；4. 结束陪看自动生成可编辑观影手账并推进羁绊统计。 |
| **M3：多角色共看 + MCP 扩展 + 跨端接入套件** | 多伴侣同房间陪看编排、标准 MCP Client 挂载外部影视服务、`/embed/avatar` 极简嵌入页（供未来 Flutter/Android WebView 复用）、冻结 `v1` OpenAPI/WS 契约文档与 Flutter/Android 接入示例代码 | 1. 两个不同人设伴侣可在同一放映室轮流吐槽且各自记忆独立；2. 可配置并调用外部 MCP 影视工具；3. 契约测试覆盖全部 `v1` REST 与 WS 消息格式。 |

---

## 10. 关键风险与缓解策略

- **模型成本与延迟控制**：聊天、视觉、记忆巩固拆成独立槽位；平时陪看以低成本字幕窗口为主，仅在画面突变或提问时传压缩关键帧；记忆巩固走后台异步任务不阻塞主对话。
- **Live2D 授权与离线可用性**：仓库绝不内置受限闭源 Live2D 模型；开箱默认提供零外网依赖的程序化 3D/开源 VRM 渲染，用户按需导入自己的 `.vrm` 或 Live2D 模型包。
- **豆瓣反爬与外部源不稳定性**：豆瓣与 TMDB 适配器严格独立、带本地缓存和降级逻辑；单源不可用时自动回退到可用源或允许客户端直传元数据，永不拖垮主对话。
- **记忆幻觉与污染**：每条自动提炼的记忆附带来源会话与置信度，支持冲突覆盖（`superseded_by`），并向用户开放完整可见、可编辑、可删除的记忆与手账管理界面。
