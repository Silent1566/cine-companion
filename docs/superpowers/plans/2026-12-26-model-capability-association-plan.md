# 模型能力识别与槽位关联实施计划

> 已获用户批准：覆盖 chat、vision、memory、embedding、tts、stt；能力按可信目录推断，未知时手动；逐能力确认并保存后生效；远程视觉须保存时明确授权且授权绑定端点。TMDB/豆瓣不作为模型槽位。

**目标：** 用户添加或编辑一个支持多种能力的主模型时能看到可信能力信息，并明确选择将其复用于现有独立能力槽位；视觉端点可发送影片帧时先展示明确外发告知。

**架构：** 将已确认关联集合保存在 `chat` provider 的 `options_json`；有效槽位缺少独立配置时只在用户已关联且能力已确认后通过 `dataclasses.replace(chat, slot=target)` 得到有效配置，绝不新增或返回重复 API Key。显式配置过的独立槽位仍优先。仅可信目录/本地模型规格能提供推断值；未知端点不发探测请求，设置界面允许用户手动确认能力。非环回视觉关联需要与当前规范化端点绑定的显式授权，端点变更使授权失效。`tools`/`thinking` 保持为聊天模型能力标签，不是槽位。TMDB/豆瓣维持现有独立资料服务。

**主要文件：**
- `backend/app/llm/router.py`：关联解析、显式槽位优先和不兼容端点授权拒绝。
- `backend/app/api/rest_config.py`：能力信息与模型关联的保存/校验和安全脱敏返回。
- `frontend/src/pages/SettingsPage.tsx` 及 `SettingsPage.css`：模型能力标签、手工确认、逐能力复用开关、远程画面出站告知和端点变更失效提示。
- `backend/app/local_ai/catalog.py`：将仓库可信本地模型目录现成能力作为可复用依据。
- `backend/tests/test_llm_router.py`, `backend/tests/test_chat_gateway.py`, `backend/tests/test_local_ai.py`, `backend/tests/test_api_config.py`（使用仓库既有测试布局时）及 `frontend/src/pages/SettingsPage.test.tsx`：路由优先级、凭据隔离、授权、已知/未知模型和界面交互。
- `docs/integration/v1-protocol.md` 或设置操作文档：仅在用户可见行为变化处更新能力共享和外发提示。

## 执行步骤

1. **先写失败测试：** 为关联槽位缺少显式独立配置、同 endpoint chat 复用、独立 slot 覆盖优先、未关联无回退、变更 remote endpoint 失效、未确认远程视觉拒绝/不送图、Key 仅来自主配置且不重复序列化等建立后端测试；为可信模型标签、未知模型手工选择、remote vision consent 及 save/cancel 生命周期建立 UI 测试。运行相关测试并保留预期红灯。
2. **实现路由和配置契约：** 关联保存在 chat options；只有聊天更新请求携带的显式关联状态改变路由；其他配置更新保持原行为。远程视觉需保存与规范化 base URL 匹配的授权，不在授权缺席/过期时回退 chat；其它槽位复用不用视觉出站授权。独立槽位依旧优先。API 不返回明文 Key，不为未知模型发图片请求。
3. **实现模型能力交互：** 根据当前已知的 provider/model/端点识别有证据的能力；本地目录明确有 `vision` 的模型展示可信标签。未知模型显示“能力未验证”，提供用户手动勾选能力。添加跨槽位复用开关，用户未勾选前保持旧独立配置；远程视觉开关附展示外发目标并阻止未授权保存；关联变更必须明确保存。关联槽位不显示重复的 Key 输入框或重复模型实体。
4. **完整验证：** router/API/UI 定向测试、Python 全量测试、前端全部 Vitest 与 `tsc --noEmit`、`git diff --check`。review 安全边界：端点归一化、URL/鉴权脱敏、未发测试图像、远程视觉授权失效、独立槽位优先、已有 provider configs/API 形状向后兼容。

## 验收标准

- 未经用户确认不创建/更改槽位关联；未知模型可手工选择但没有自动能力探测或图片请求。
- 显式槽位配置始终优先；用户确认关联的未配置槽位可用同一模型，不复制密钥。
- 远程视觉必须给出对应有效端点的明确保存授权；更换端点后需重新授权。
- 无关联或无远程授权时，vision 不会暗中回退 chat 发送帧。
- 既有字段、接口、SQLite 数据结构和旧配置在未启用关联时保持兼容。
- 所有相关自动化和全量回归通过；不改 DSH 项目、不提交或发布。
