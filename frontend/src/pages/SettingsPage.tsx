import { ChangeEvent, FormEvent, useEffect, useMemo, useState } from "react";
import { Check, Cloud, KeyRound, RefreshCw, Save, ShieldCheck, Sparkles, Trash2, Upload, UserRound, WandSparkles, X } from "lucide-react";
import { api, configureClient, type AvatarAsset, type Persona, type ProviderConfig } from "../api/client";
import { useAppStore } from "../stores/appStore";

const slots = ["chat", "vision", "memory", "embedding", "tts", "stt", "tmdb", "douban"] as const;
type Slot = typeof slots[number];
interface ProviderDraft { slot: Slot; provider: string; base_url: string; model: string; api_key: string; api_key_masked: string; has_api_key: boolean }
const makeSlot = (slot: Slot): ProviderDraft => ({ slot, provider: "", base_url: "", model: "", api_key: "", api_key_masked: "", has_api_key: false });
const slotNames: Record<Slot, string> = { chat: "对话", vision: "视觉", memory: "记忆", embedding: "向量", tts: "语音合成", stt: "语音识别", tmdb: "TMDB", douban: "豆瓣" };
const starterMap = { happy: "smile", amused: "smile", surprised: "surprised", thinking: "thinking", touched: "touched", annoyed: "angry", sleepy: "relaxed", neutral: "neutral" };

export function SettingsPage() {
  const storedBaseUrl = useAppStore(state => state.baseUrl); const storedToken = useAppStore(state => state.token);
  const setApiSettings = useAppStore(state => state.setApiSettings); const setAuthenticated = useAppStore(state => state.setAuthenticated);
  const personas = useAppStore(state => state.personas); const activePersonaId = useAppStore(state => state.activePersonaId);
  const setPersonas = useAppStore(state => state.setPersonas); const selectPersona = useAppStore(state => state.selectPersona);
  const [baseUrl, setBaseUrl] = useState(storedBaseUrl); const [token, setToken] = useState(storedToken);
  const [connection, setConnection] = useState<"idle" | "checking" | "connected">("idle");
  const [providers, setProviders] = useState<ProviderDraft[]>(slots.map(makeSlot)); const [providerBusy, setProviderBusy] = useState(false);
  const [avatars, setAvatars] = useState<AvatarAsset[]>([]); const [avatarName, setAvatarName] = useState("");
  const [expressionText, setExpressionText] = useState(JSON.stringify(starterMap, null, 2)); const [editingAssetId, setEditingAssetId] = useState<string | null>(null);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const activePersona = useMemo(() => personas.find(persona => persona.id === activePersonaId), [personas, activePersonaId]);
  const editableAvatar = useMemo(() => avatars.find(asset => asset.id === editingAssetId), [avatars, editingAssetId]);

  async function loadSettingsData(): Promise<void> {
    try {
      const [providerResult, avatarResult, personaResult] = await Promise.all([
        api.get<{ slots: ProviderConfig[] }>("/api/v1/config/providers"),
        api.get<{ avatars: AvatarAsset[] }>("/api/v1/avatars"),
        api.get<Persona[]>("/api/v1/personas"),
      ]);
      const configured = new Map(providerResult.slots.map(item => [item.slot, item]));
      setProviders(slots.map(slot => { const item = configured.get(slot); return { ...makeSlot(slot), provider: item?.provider ?? "", base_url: item?.base_url ?? "", model: item?.model ?? "", api_key_masked: item?.api_key_masked ?? "", has_api_key: item?.has_api_key ?? false }; }));
      setAvatars(avatarResult.avatars ?? []); setPersonas(personaResult); setConnection("connected");
    } catch (issue) { setConnection("idle"); setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "设置数据暂时无法载入" }); }
  }

  useEffect(() => {
    if (useAppStore.getState().authenticated) { setConnection("connected"); void loadSettingsData(); }
  }, []);
  useEffect(() => { if (editableAvatar) setExpressionText(JSON.stringify(editableAvatar.expression_map ?? starterMap, null, 2)); }, [editableAvatar]);

  async function verifyConnection(event: FormEvent): Promise<void> {
    event.preventDefault(); setConnection("checking"); setMessage(null);
    const previousBase = useAppStore.getState().baseUrl; const previousToken = useAppStore.getState().token;
    configureClient(baseUrl, token);
    try {
      const health = await api.get<{ status?: string; version?: string; auth_required?: boolean }>("/api/v1/health");
      await api.get<{ ok: boolean }>("/api/v1/auth/check");
      setApiSettings(baseUrl, token); setAuthenticated(true); setConnection("connected");
      setMessage({ kind: "success", text: `服务已连接 · ${health.version ?? "影伴 Core"}${health.auth_required ? " · Token 已验证" : " · 本机免密"}` });
      await loadSettingsData();
    } catch (issue) {
      configureClient(previousBase, previousToken); setAuthenticated(false); setConnection("idle");
      setMessage({ kind: "error", text: issue instanceof Error ? `连接未通过：${issue.message}` : "无法连接服务，请检查地址与 Token。" });
    }
  }

  function updateProvider(slot: Slot, field: keyof Omit<ProviderDraft, "slot" | "api_key_masked" | "has_api_key">, value: string): void {
    setProviders(current => current.map(row => row.slot === slot ? { ...row, [field]: value } : row));
  }
  async function saveProviders(): Promise<void> {
    const configured = providers.filter(row => row.provider.trim());
    if (!configured.length) { setMessage({ kind: "error", text: "请至少填写一个服务商，再保存配置。" }); return; }
    setProviderBusy(true); setMessage(null);
    try {
      const result = await api.put<{ slots: ProviderConfig[] }>("/api/v1/config/providers", { slots: configured.map(row => ({ slot: row.slot, provider: row.provider.trim(), base_url: row.base_url.trim(), model: row.model.trim(), ...(row.api_key.trim() ? { api_key: row.api_key.trim() } : {}) })) });
      const saved = new Map(result.slots.map(item => [item.slot, item]));
      setProviders(slots.map(slot => { const item = saved.get(slot); return { ...makeSlot(slot), provider: item?.provider ?? "", base_url: item?.base_url ?? "", model: item?.model ?? "", api_key_masked: item?.api_key_masked ?? "", has_api_key: item?.has_api_key ?? false }; }));
      setMessage({ kind: "success", text: "服务槽位已保存。未填写的新密钥会保留服务端已有值。" });
    } catch (issue) { setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "服务槽位未能保存" }); } finally { setProviderBusy(false); }
  }

  async function uploadAvatar(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    const file = event.target.files?.[0]; if (!file) return;
    const name = avatarName.trim() || file.name.replace(/\.(vrm|zip)$/i, ""); setMessage(null);
    try { const asset = await api.uploadAvatar(file, name); setAvatars(current => [...current, asset]); setEditingAssetId(asset.id); setAvatarName(""); setMessage({ kind: "success", text: `${asset.name} 已加入形象库。` }); }
    catch (issue) { setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "形象导入失败，请检查 VRM 或 Live2D ZIP 文件。" }); } finally { event.target.value = ""; }
  }

  async function assignAvatar(asset: AvatarAsset): Promise<void> {
    if (!activePersona) { setMessage({ kind: "error", text: "请先创建或选择一位影伴，再分配形象。" }); return; }
    try { const updated = await api.patch<Persona>(`/api/v1/personas/${encodeURIComponent(activePersona.id)}`, { avatar_asset_id: asset.id }); setPersonas(personas.map(persona => persona.id === updated.id ? updated : persona)); selectPersona(updated.id); setMessage({ kind: "success", text: `${asset.name} 已分配给 ${updated.name}。` }); }
    catch (issue) { setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "形象分配失败" }); }
  }

  async function saveExpressionMap(): Promise<void> {
    if (!editableAvatar) return;
    try { const expressionMap = JSON.parse(expressionText) as Record<string, string>; await api.patch<AvatarAsset>(`/api/v1/avatars/${encodeURIComponent(editableAvatar.id)}`, { expression_map: expressionMap }); setAvatars(current => current.map(asset => asset.id === editableAvatar.id ? { ...asset, expression_map: expressionMap } : asset)); setMessage({ kind: "success", text: "表情映射已保存。" }); }
    catch (issue) { setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "表情映射必须是有效 JSON" }); }
  }
  async function deleteAvatar(asset: AvatarAsset): Promise<void> {
    if (asset.is_builtin) return;
    try { await api.delete(`/api/v1/avatars/${encodeURIComponent(asset.id)}`); setAvatars(current => current.filter(item => item.id !== asset.id)); if (editingAssetId === asset.id) setEditingAssetId(null); const result = await api.get<Persona[]>("/api/v1/personas"); setPersonas(result); setMessage({ kind: "success", text: `${asset.name} 已删除。使用它的影伴已恢复内置形象。` }); }
    catch (issue) { setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "自定义形象未能删除" }); }
  }

  return <div className="page-content settings-page">
    <header className="page-heading"><div><h1>把影伴，调成你习惯的样子</h1><p>服务地址、模型槽位、语音和形象，都在这里安静地对齐。</p></div><div className="page-heading-mark"><WandSparkles size={20} /><span>配置中心</span></div></header>
    {message && <div className={message.kind === "error" ? "notice notice-error" : "notice notice-success"} role={message.kind === "error" ? "alert" : "status"}><span>{message.text}</span><button onClick={() => setMessage(null)} aria-label="关闭提示"><X size={14} /></button></div>}
    <div className="settings-layout"><main className="settings-main">
      <section className="settings-section panel api-gate"><div className="section-title-row"><div><h2><ShieldCheck size={18} />服务与鉴权</h2><p>验证健康状态和访问 Token 后，才会加载配置。</p></div><span className={`gate-state ${connection}`}>{connection === "connected" ? "已验证" : connection === "checking" ? "检查中" : "未连接"}</span></div><form className="api-form" onSubmit={event => void verifyConnection(event)}><label>API Base URL<input value={baseUrl} onChange={event => setBaseUrl(event.target.value)} placeholder="留空使用同源，或填写 http://127.0.0.1:8765" /></label><label>Bearer Token<input type="password" value={token} onChange={event => setToken(event.target.value)} placeholder="可选；服务开启鉴权时必填" autoComplete="off" /></label><button className="button button-primary" disabled={connection === "checking"}><Check size={15} />{connection === "checking" ? "正在验证…" : "验证并保存"}</button></form></section>
      <section className="settings-section panel providers-section"><div className="section-title-row"><div><h2><Cloud size={18} />模型与服务槽位</h2><p>每个能力可以单独连接兼容服务。留空密钥不会覆盖已保存的密钥。</p></div><button className="icon-button" onClick={() => void loadSettingsData()} aria-label="刷新服务配置" disabled={connection !== "connected"}><RefreshCw size={15} /></button></div><div className="provider-table-wrap"><table className="provider-table"><thead><tr><th>能力</th><th>服务商</th><th>Base URL</th><th>模型</th><th>API Key</th></tr></thead><tbody>{providers.map(row => <tr key={row.slot}><th scope="row"><span className="slot-dot" />{slotNames[row.slot]}</th><td><input value={row.provider} onChange={event => updateProvider(row.slot, "provider", event.target.value)} placeholder="provider id" /></td><td><input value={row.base_url} onChange={event => updateProvider(row.slot, "base_url", event.target.value)} placeholder="默认端点" /></td><td><input value={row.model} onChange={event => updateProvider(row.slot, "model", event.target.value)} placeholder="模型名称" /></td><td><input type="password" value={row.api_key} onChange={event => updateProvider(row.slot, "api_key", event.target.value)} placeholder={row.has_api_key ? row.api_key_masked : "可选"} autoComplete="new-password" /></td></tr>)}</tbody></table></div><div className="table-footer"><span><KeyRound size={14} />服务端只返回脱敏后的密钥提示。</span><button className="button button-primary" onClick={() => void saveProviders()} disabled={providerBusy || connection !== "connected"}><Save size={15} />{providerBusy ? "保存中…" : "保存槽位"}</button></div></section>
    </main><aside className="settings-side"><section className="settings-section panel avatar-manager"><div className="section-title-row"><div><h2><UserRound size={18} />形象管理</h2><p>{activePersona ? `当前影伴：${activePersona.name}` : "先选择一位影伴"}</p></div></div><label className="upload-drop"><input type="file" accept=".vrm,.zip" onChange={event => void uploadAvatar(event)} /><span className="upload-icon"><Upload size={18} /></span><strong>导入自定义形象</strong><small>VRM 文件或 Live2D ZIP · 存储在本机服务</small><span className="upload-meta">选择文件</span></label><label className="avatar-name-input">形象名称<input value={avatarName} onChange={event => setAvatarName(event.target.value)} placeholder="留空时使用文件名" /></label><div className="avatar-list">{avatars.length ? avatars.map(asset => <article className={`avatar-row ${activePersona?.avatar_asset_id === asset.id ? "assigned" : ""}`} key={asset.id}><div className="avatar-icon">{asset.format === "vrm" ? "3D" : asset.format === "live2d" ? "2D" : <Sparkles size={14} />}</div><div className="avatar-meta"><strong>{asset.name}</strong><small>{asset.is_builtin ? "内置程序化形象" : asset.format === "vrm" ? "VRM 3D 模型" : "Live2D 素材包"}</small></div><button className="text-button" onClick={() => void assignAvatar(asset)} disabled={connection !== "connected"}>{activePersona?.avatar_asset_id === asset.id ? "已使用" : "分配"}</button>{!asset.is_builtin && <button className="icon-button danger" onClick={() => void deleteAvatar(asset)} aria-label={`删除 ${asset.name}`}><Trash2 size={14} /></button>}</article>) : <div className="empty-state mini-empty"><UserRound size={18} /><p>连接后载入形象库。</p></div>}</div></section>
      <section className="settings-section panel expression-editor"><div className="section-title-row"><div><h2>表情映射</h2><p>{editableAvatar ? editableAvatar.name : "选择一个自定义形象来编辑"}</p></div></div><select value={editingAssetId ?? ""} onChange={event => setEditingAssetId(event.target.value || null)} aria-label="选择形象"><option value="">选择形象</option>{avatars.filter(asset => !asset.is_builtin).map(asset => <option key={asset.id} value={asset.id}>{asset.name}</option>)}</select><textarea value={expressionText} onChange={event => setExpressionText(event.target.value)} rows={7} spellCheck={false} aria-label="表情映射 JSON" disabled={!editableAvatar} /><div className="expression-footer"><span>标准情绪对应模型表情名称</span><button className="button button-secondary" onClick={() => void saveExpressionMap()} disabled={!editableAvatar}><Save size={14} />保存映射</button></div></section></aside></div>
    <footer className="settings-footnote"><span>接口均由本地 CineCompanion 服务处理</span><span>不加载远程形象、模型或字体资源</span></footer>
  </div>;
}
