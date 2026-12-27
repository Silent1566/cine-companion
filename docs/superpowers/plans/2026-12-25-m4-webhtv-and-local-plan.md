# M4 WebHTV & Local Experience Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 Windows 上的 WebHTV 和影伴在不复制角色、模型或记忆的情况下按真实进度陪看，同时补齐影伴独立使用时的几条本地链路。

**Architecture:** 按工作区隔离；WebHTV 和影伴共用既有 v1，会话由 PC 按剧集管理；MCP 是独立的窄只读环回适配器。并行工作只占用各自的写边界，合并、构建和验收由 Lead 负责。

**Tech Stack:** Flutter/Dart（PC 宿主）、FastAPI/SQLite、React/TypeScript/Vitest、PowerShell/uv。

**Specification:** [`2026-12-25-m4-webhtv-and-local-design.md`](../specs/2026-12-25-m4-webhtv-and-local-design.md)

## Wave 1 — 独立可测的七条线

### A. WebHTV v1 客户端和原生入口（dev1）
- [x] 先用假 REST/WS 验证鉴权、进度→已播放字幕→可用的事件压缩帧→提问顺序、变化限频、无画面降级、断线和换集。
- [x] 实现窄会话客户端、播放器文本聊天和生命周期；PC 原有独立画面和 AI 字幕功能保持原状。
- [x] 交付一致的播放快照 `Map<String, Object?>?` 投影，供后续 MCP UI 接线复用。

### B. WebHTV 本机 MCP server（dev1）
- [x] 在独立测试中覆盖启停、协议握手、Bearer、来源检查、JSON 上限、工具白名单与字幕过滤。
- [x] 实现仅环回的无外部运行时只读适配器；与 A 的播放器 UI 不共改。

### C. 窗口浏览器陪看及硬字幕（影伴）
- [x] 用既有陪看测试先固定校准、跳转／晚到反馈、防剧透与字幕来源优先级。
- [x] 接通手动时钟和有时间戳的硬字幕；沿用窗口采样与现有视觉槽，报告明确失败／无字幕。

### D. 本地模型试跑与回退（影伴）
- [x] 在假 Ollama 下测试未安装／推理失败不污染槽位，试跑成功后能切换并恢复前一配置。
- [x] 引入限时显式验证与安全回退；输出有限指标而不采集用户提示、回复或原始错误。

### E. 离线语音格式（影伴）
- [x] 测试 PCM 16-bit RIFF WAV 字节、非目标采样率、停止录音与资源释放，保留云端兼容。
- [x] 打通浏览器录音到本地识别，离线播报和 VAD 用替身／离线夹具验收。

### F. 插件可执行的片源和语音扩展（影伴）
- [x] 先测试示例的安装、启禁、查询／播报和卸载，插件故障不影响默认提供方。
- [x] 按现有插件设计接入；兼容 v1 声明和已有可信插件，不默认带入未知代码。

### G. Windows 分发和回忆手账备份（影伴）
- [x] 先测试备份恢复、目录白名单、损坏验证、复制数据升级，不能触及正式数据库。
- [x] 交付可重建 Windows Release 目录、独立备份／恢复命令和操作说明；不打包机器环境、用户历史、令牌、站源或权重。

## Wave 2 — 连接与上线前验收
- [x] 把独立 MCP 绑到 WebHTV 的显式开关与实时快照，默认停用；确认暂停与回退仅有人工确认路径。
- [x] 用本机假模型／合成安全字幕做双端互通，并用至少一个 MCP 客户端验证协议。
- [x] 验收社区目录、兼容和更新回退边界；任何新增可信 Python 机制均不得宣称 OS 级隔离，未审查包不会自动安装。
- [x] 跑影伴后端全量、TypeScript/Vitest/Vite；逐模块核对前后 diff 和风险较高的视觉变更。
- [x] `puro -e webhtv flutter` 检查／测试／构建 dev1 Release；检查 `data/app.so` 和依赖，并保留其他工作区运行实例。
- [ ] 记录实际已验证和仍需实机验证的项目、独立本地提交；不 push，不改真实生产配置。

### 本地验收记录（M4）

- 影伴：指定隔离 Release 的后端 473 项通过，符号链接不可用跳过 1 项；前端 172 项通过，类型检查及 Vite 构建通过。目录版为源码后端与预构建前端，不含用户库、模型或用户插件。
- 播放器 → 当前播放 AI 业务 → 影伴陪看：先获取角色，再显式开始。真实环回 REST / WS、临时库和替身模型已验证流式回复、已播字幕过滤及事件帧。MDK 或取帧失败时降级。
- 播放器 → 当前播放 AI 业务 → 本机只读 MCP：默认关闭。选择开启后，将显示的 Streamable HTTP 地址与 Authorization 请求头填入可信本机客户端，勿将令牌拼入地址。返回播放器不停止共享；关闭共享或退出播放器后失效。影伴 MCP 客户端已验证读取、回退过滤、轮换和停用。
- WebHTV 定向静态分析和联合测试 25 项通过。已按锁文件准备并离线验证 Python 运行包；dev1 Windows Release 构建退出 0，并核对 data/app.so 新鲜度及运行库。
- 需设备验收：实际站源逐次起播的 [diagnostics] engine=、清单总长、跳转实际落点、完播及下一集起播；MPV 取帧、OCR、物理麦克风和扬声器、实际模型效果与全新机器安装。未推送或发布。
