import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Check, CheckCircle2, FlaskConical, Globe2, KeyRound, Plus, RefreshCw, Save, Server, ShieldCheck, Trash2, X } from "lucide-react";
import { api, ApiError, type McpPreset, type McpServer, type McpServerUpdate, type McpTestResult, type McpToolSpec, type McpTransport } from "../api/client";
import { useAppStore } from "../stores/appStore";
import "./McpSettingsPanel.css";

export interface McpSecretRow { key: string; value: string; masked?: string; removed?: boolean }
export interface McpDraft {
  id?: string; name: string; transport: McpTransport; enabled: boolean;
  command: string; argsText: string; url: string; timeout: string; allowedToolsText: string; description: string;
  envRows: McpSecretRow[]; headerRows: McpSecretRow[]; clearEnv: boolean; clearHeaders: boolean; originalTarget?: string;
}

const emptyDraft = (): McpDraft => ({
  name: "", transport: "stdio", enabled: true, command: "", argsText: "", url: "", timeout: "30",
  allowedToolsText: "", description: "", envRows: [], headerRows: [], clearEnv: false, clearHeaders: false,
});
const targetKey = (transport: McpTransport, command: string, args: string[], url: string): string =>
  JSON.stringify(transport === "stdio" ? [transport, command.trim(), args] : [transport, url.trim()]);

export function draftFromPreset(preset: McpPreset): McpDraft {
  return { ...emptyDraft(), name: preset.name, transport: preset.transport, command: preset.command ?? "",
    argsText: JSON.stringify(preset.args ?? []), url: preset.url ?? "", timeout: String(preset.timeout_seconds ?? 30),
    allowedToolsText: (preset.allowed_tools ?? []).join(", "), description: preset.description ?? "" };
}

export function draftFromServer(server: McpServer): McpDraft {
  const toRows = (keys: string[], masked: Record<string, string>): McpSecretRow[] =>
    [...new Set([...keys, ...Object.keys(masked)])].map(key => ({ key, value: "", masked: masked[key] || "已保存" }));
  return { ...emptyDraft(), id: server.id, name: server.name, transport: server.transport, enabled: server.enabled,
    command: server.command ?? "", argsText: JSON.stringify(server.args ?? []), url: server.url ?? "",
    timeout: String(server.timeout_seconds ?? 30), allowedToolsText: (server.allowed_tools ?? []).join(", "),
    description: server.description ?? "", envRows: toRows(server.env_keys ?? [], server.env_masked ?? {}),
    headerRows: toRows(server.header_keys ?? [], server.headers_masked ?? {}),
    originalTarget: targetKey(server.transport, server.command ?? "", server.args ?? [], server.url ?? "") };
}

export function parseMcpArgs(text: string): string[] {
  const value = text.trim();
  if (!value) return [];
  if (value.startsWith("[")) {
    try {
      const parsed: unknown = JSON.parse(value);
      if (Array.isArray(parsed) && parsed.every(item => typeof item === "string")) return parsed;
    } catch { /* provide a single actionable validation error */ }
    throw new Error("参数 JSON 必须是字符串数组，例如 [\"-y\", \"dsh-free-search-mcp\"]。");
  }
  if (/[\r\n]/.test(value)) return value.split(/\r?\n/).map(item => item.trim()).filter(Boolean);
  const result: string[] = [];
  let token = ""; let quote = ""; let started = false;
  for (let i = 0; i < value.length; i += 1) {
    const char = value[i];
    if (quote) {
      if (char === quote) quote = "";
      else if (char === "\\" && value[i + 1] === quote && quote === "\"") { token += value[++i]; }
      else token += char;
    } else if (char === "\"" || char === "'") { quote = char; started = true; }
    else if (/\s/.test(char)) { if (started) { result.push(token); token = ""; started = false; } }
    else { token += char; started = true; }
  }
  if (quote) throw new Error("参数中的引号未闭合，请补全引号或改用每行一个参数。");
  if (started) result.push(token);
  return result;
}

export function parseAllowedTools(text: string): string[] {
  return [...new Set(text.split(/[,，\r\n]+/).map(item => item.trim()).filter(Boolean))];
}

function secretChanges(rows: McpSecretRow[]): { values?: Record<string, string>; removed: string[] } {
  const values: Array<[string, string]> = []; const removed: string[] = []; const used = new Set<string>();
  for (const row of rows) {
    const key = row.key.trim();
    if (row.removed) { if (key && row.masked !== undefined) removed.push(key); continue; }
    if (!key && !row.value) continue;
    if (!key) throw new Error("请为每个环境变量或请求头填写键名。");
    if (used.has(key)) throw new Error(`键名 ${key} 重复，请合并后再试。`);
    used.add(key);
    if (row.value) values.push([key, row.value]);
    else if (row.masked === undefined) throw new Error(`请填写 ${key} 的值，或移除该行。已保存的值可留空保留。`);
  }
  return { values: values.length ? Object.fromEntries(values) : undefined, removed };
}

export function buildMcpPayload(draft: McpDraft): McpServerUpdate {
  const name = draft.name.trim(); const timeout = Number(draft.timeout);
  if (!name) throw new Error("请给这项 MCP 服务起个名字。");
  if (!Number.isFinite(timeout) || timeout < 3 || timeout > 120) throw new Error("超时时间必须在 3 至 120 秒之间。");
  const args = draft.transport === "stdio" ? parseMcpArgs(draft.argsText) : [];
  if (draft.transport === "stdio" && !draft.command.trim()) throw new Error("请填写启动命令，例如 npx 或可执行文件路径。");
  if (draft.transport === "streamable_http") {
    let url: URL;
    try { url = new URL(draft.url.trim()); } catch { throw new Error("请填写有效的 MCP HTTP 地址。"); }
    if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) throw new Error("MCP 地址仅支持 http(s)，认证信息请放在请求头中。");
  }
  const env = secretChanges(draft.envRows); const headers = secretChanges(draft.headerRows);
  const targetChanged = draft.originalTarget && draft.originalTarget !== targetKey(draft.transport, draft.command, args, draft.url);
  const preserved = draft.transport === "stdio"
    ? !draft.clearEnv && draft.envRows.some(row => row.masked !== undefined && !row.removed && !row.value)
    : !draft.clearHeaders && draft.headerRows.some(row => row.masked !== undefined && !row.removed && !row.value);
  if (targetChanged && preserved) throw new Error("连接目标已更换。为保护已存密钥，请重新填写当前目标的值，或勾选清空已存值后再测试 / 保存。");
  return { name, transport: draft.transport, enabled: draft.enabled, timeout_seconds: timeout,
    allowed_tools: parseAllowedTools(draft.allowedToolsText), description: draft.description.trim(),
    ...(draft.transport === "stdio" ? { command: draft.command.trim(), args, ...(env.values ? { env: env.values } : {}) }
      : { url: draft.url.trim(), ...(headers.values ? { headers: headers.values } : {}) }),
    ...(draft.id ? { ...(env.removed.length ? { remove_env_keys: env.removed } : {}), ...(draft.clearEnv ? { clear_env: true } : {}),
      ...(headers.removed.length ? { remove_header_keys: headers.removed } : {}), ...(draft.clearHeaders ? { clear_headers: true } : {}) } : {}),
  };
}

export function formatMcpError(issue: unknown): string {
  if (issue instanceof ApiError && issue.status === 401) return "影伴服务鉴权未通过，请在「影伴服务与鉴权」中检查访问 Token，再刷新工具列表。";
  return issue instanceof Error ? issue.message : "MCP 服务暂不可用，请检查影伴服务连接后重试。";
}

function safeError(issue: unknown, draft?: McpDraft): string {
  let message = formatMcpError(issue);
  for (const row of [...(draft?.envRows ?? []), ...(draft?.headerRows ?? [])]) {
    if (row.value) message = message.split(row.value).join("••••");
  }
  return message;
}

function SecretFields({ kind, rows, onChange, clear, onClear }: {
  kind: "env" | "headers"; rows: McpSecretRow[]; onChange: (rows: McpSecretRow[]) => void; clear: boolean; onClear: (clear: boolean) => void;
}) {
  const label = kind === "env" ? "环境变量" : "请求头";
  const change = (index: number, patch: Partial<McpSecretRow>) => onChange(rows.map((row, i) => i === index ? { ...row, ...patch } : row));
  return <div className="mcp-secret-fields">
    <div className="mcp-subheading"><strong><KeyRound size={13} />{label}</strong><button className="text-button" type="button" onClick={() => onChange([...rows, { key: "", value: "" }])}><Plus size={12} />添加{label}</button></div>
    <p className="mcp-hint">值只在当前编辑期间保留，浏览器不会存储。已存值只显示脱敏提示，留空保留。</p>
    {rows.map((row, index) => row.removed ? <div className="mcp-secret-removed" key={index}><span>将移除 {row.key}</span><button className="text-button" type="button" onClick={() => change(index, { removed: false })}>撤销移除</button></div>
      : <div className="mcp-secret-row" key={index}>
        <input aria-label={`${label}键 ${index + 1}`} value={row.key} disabled={row.masked !== undefined} onChange={event => change(index, { key: event.target.value })} placeholder={kind === "env" ? "例如 API_KEY" : "例如 Authorization"} autoComplete="off" />
        <input type="password" aria-label={`${label}值 ${row.key || index + 1}`} value={row.value} onChange={event => change(index, { value: event.target.value })} autoComplete="new-password" placeholder={row.masked !== undefined ? clear ? "已存值将清空；可填写新值" : `已保存（${row.masked}），留空保留` : "填写值（不会明文显示）"} />
        <button type="button" className="icon-button danger" aria-label={`移除${label} ${row.key || index + 1}`} onClick={() => row.masked !== undefined ? change(index, { removed: true, value: "" }) : onChange(rows.filter((_, i) => i !== index))}><Trash2 size={13} /></button>
      </div>)}
    {rows.some(row => row.masked !== undefined) && <label className="mcp-checkbox"><input type="checkbox" checked={clear} onChange={event => onClear(event.target.checked)} />清空此服务已存{label}（可另填新值）</label>}
  </div>;
}

interface EditorProps { draft: McpDraft; onChange: (draft: McpDraft) => void; onSave: () => void; onTest: () => void; onCancel: () => void; busy: boolean; testing?: boolean }
export function McpServerEditor({ draft, onChange, onSave, onTest, onCancel, busy, testing = false }: EditorProps) {
  const update = (patch: Partial<McpDraft>) => onChange({ ...draft, ...patch });
  const submit = (event: FormEvent) => { event.preventDefault(); onSave(); };
  return <form className="mcp-editor" onSubmit={submit} aria-label={draft.id ? "编辑 MCP 服务" : "添加 MCP 服务"}>
    <div className="mcp-subheading"><h3>{draft.id ? "编辑 MCP 服务" : "添加 MCP 服务"}</h3><button className="text-button" type="button" onClick={onCancel} disabled={busy}>取消</button></div>
    <fieldset disabled={busy}><div className="mcp-form-grid">
      <label>服务名称<input required value={draft.name} onChange={event => update({ name: event.target.value })} placeholder="例如 DSH 免费联网搜索" /></label>
      <label>连接方式<select value={draft.transport} onChange={event => update({ transport: event.target.value as McpTransport })}><option value="stdio">Stdio · 本机命令</option><option value="streamable_http">Streamable HTTP · 服务地址</option></select></label>
      {draft.transport === "stdio" ? <>
        <label className="mcp-wide">启动命令<input required value={draft.command} onChange={event => update({ command: event.target.value })} placeholder="npx、node 或可执行文件完整路径" autoComplete="off" /></label>
        <label className="mcp-wide">启动参数<textarea rows={2} value={draft.argsText} onChange={event => update({ argsText: event.target.value })} placeholder={'每行一个参数，或空格分隔 / JSON 数组，如 ["-y", "dsh-free-search-mcp"]'} /><span className="mcp-hint">路径含空格时请用引号；每行一个参数时原样保留该行。</span></label>
        <div className="mcp-wide"><SecretFields kind="env" rows={draft.envRows} onChange={envRows => update({ envRows })} clear={draft.clearEnv} onClear={clearEnv => update({ clearEnv })} /></div>
      </> : <>
        <label className="mcp-wide">MCP 服务地址<input required type="url" value={draft.url} onChange={event => update({ url: event.target.value })} placeholder="https://your-server.example/mcp" autoComplete="off" /><span className="mcp-hint">使用 Streamable HTTP 端点；认证信息请放在下方请求头中。</span></label>
        <div className="mcp-wide"><SecretFields kind="headers" rows={draft.headerRows} onChange={headerRows => update({ headerRows })} clear={draft.clearHeaders} onClear={clearHeaders => update({ clearHeaders })} /></div>
      </>}
      <label>超时时间（秒）<input required type="number" min="3" max="120" value={draft.timeout} onChange={event => update({ timeout: event.target.value })} /></label>
      <label className="mcp-enabled-field"><span>保存后启用</span><span className="mcp-checkbox"><input type="checkbox" checked={draft.enabled} onChange={event => update({ enabled: event.target.checked })} />允许影伴使用此服务</span></label>
      <label className="mcp-wide">允许使用的工具（可选）<input value={draft.allowedToolsText} onChange={event => update({ allowedToolsText: event.target.value })} placeholder="例如 web_search, fetch；留空允许此服务的全部工具" /><span className="mcp-hint">工具名用逗号分隔，也可测试连接后点击下方工具加入允许列表。</span></label>
      <label className="mcp-wide">备注<textarea rows={2} value={draft.description} onChange={event => update({ description: event.target.value })} placeholder="记下这项工具适合核对哪些资料" /></label>
    </div><div className="mcp-editor-actions"><span className="mcp-hint">测试只连接当前草稿，不保存配置。</span><div><button type="button" className="button button-secondary" onClick={onTest}><FlaskConical size={14} />{testing ? "测试中…" : "测试连接"}</button><button type="submit" className="button button-primary"><Save size={14} />{busy && !testing ? "保存中…" : "保存 MCP 服务"}</button></div></div></fieldset>
  </form>;
}

function ToolPreview({ tools, selected, onToggle, disabled = false }: { tools: McpToolSpec[]; selected?: string[]; onToggle?: (name: string) => void; disabled?: boolean }) {
  return <ul className="mcp-tool-list">{tools.map(tool => <li key={tool.qualified_name || `${tool.server_id}:${tool.name}`}>
    {onToggle ? <button type="button" disabled={disabled} className={selected?.includes(tool.name) ? "mcp-tool-choice selected" : "mcp-tool-choice"} aria-pressed={selected?.includes(tool.name) ?? false} onClick={() => onToggle(tool.name)}><Check size={12} /><span><strong>{tool.name}</strong><small>{tool.description || tool.server_name}</small></span></button>
      : <div className="mcp-tool-copy"><strong>{tool.name}</strong><small>{tool.description || tool.server_name}</small></div>}
  </li>)}</ul>;
}

export function McpConnectionPreview({ result, draft, onToggle, disabled = false }: {
  result: McpTestResult & { isDraft: boolean }; draft: McpDraft | null; onToggle: (name: string) => void; disabled?: boolean;
}) {
  const editable = result.isDraft && draft !== null;
  return <div className="mcp-preview">
    <div className="mcp-subheading"><h3>连接预览 · {result.server_name}</h3><span className="mcp-hint tabular">{Math.round(result.latency_ms)} ms</span></div>
    {editable && <p className="mcp-hint">点击工具可加入 / 移出允许列表；留空表示允许全部工具。</p>}
    {result.tools.length ? <ToolPreview tools={result.tools} selected={editable ? parseAllowedTools(draft.allowedToolsText) : undefined} onToggle={editable ? onToggle : undefined} disabled={disabled} />
      : <p className="mcp-empty">连接已通，服务暂未提供可用工具。</p>}
  </div>;
}

export function McpSettingsPanel({ serviceConnected = true }: { serviceConnected?: boolean }) {
  const baseUrl = useAppStore(state => state.baseUrl); const token = useAppStore(state => state.token);
  const [servers, setServers] = useState<McpServer[]>([]); const [presets, setPresets] = useState<McpPreset[]>([]);
  const [draft, setDraft] = useState<McpDraft | null>(null); const [loading, setLoading] = useState(false);
  const [action, setAction] = useState<string | null>(null); const [feedback, setFeedback] = useState<{ error: boolean; text: string } | null>(null);
  const [testResult, setTestResult] = useState<(McpTestResult & { isDraft: boolean }) | null>(null); const [catalog, setCatalog] = useState<McpToolSpec[] | null>(null);
  const [catalogErrors, setCatalogErrors] = useState<Array<{ server_id: string; server_name: string; detail: string }>>([]);
  const [deleteId, setDeleteId] = useState<string | null>(null); const epoch = useRef(0);
  const disabled = loading || action !== null || !serviceConnected;

  const reload = useCallback(async (expectedEpoch: number) => {
    setLoading(true); setFeedback(null);
    const [serverResult, presetResult] = await Promise.allSettled([api.getMcpServers(), api.getMcpPresets()]);
    if (expectedEpoch !== epoch.current) return;
    if (serverResult.status === "fulfilled") setServers(serverResult.value.servers ?? []);
    if (presetResult.status === "fulfilled") setPresets(presetResult.value.presets ?? []);
    const rejected = [serverResult, presetResult].find(result => result.status === "rejected");
    if (rejected?.status === "rejected") setFeedback({ error: true, text: formatMcpError(rejected.reason) });
    setLoading(false);
  }, []);

  useEffect(() => {
    const currentEpoch = ++epoch.current;
    setServers([]); setPresets([]); setDraft(null); setAction(null); setTestResult(null); setCatalog(null); setCatalogErrors([]); setDeleteId(null); setFeedback(null); setLoading(false);
    if (serviceConnected) void reload(currentEpoch);
    return () => { epoch.current += 1; };
  }, [baseUrl, token, serviceConnected, reload]);

  const openDraft = (next: McpDraft) => { setDraft(next); setTestResult(null); setFeedback(null); setDeleteId(null); };
  const changeDraft = (next: McpDraft) => { setDraft(next); setTestResult(null); setFeedback(null); };

  async function saveDraft(): Promise<void> {
    if (!draft || disabled) return;
    const currentEpoch = epoch.current; setAction("save"); setFeedback(null);
    try {
      const payload = buildMcpPayload(draft);
      const saved = draft.id ? await api.updateMcpServer(draft.id, payload) : await api.createMcpServer(payload);
      if (currentEpoch !== epoch.current) return;
      setServers(current => [...current.filter(server => server.id !== saved.id), saved]);
      setDraft(null); setTestResult(null); setCatalog(null);
      setFeedback({ error: false, text: `${saved.name} 已保存${saved.enabled ? "并启用" : "，暂未启用"}。` });
    } catch (issue) { if (currentEpoch === epoch.current) setFeedback({ error: true, text: safeError(issue, draft) }); }
    finally { if (currentEpoch === epoch.current) setAction(null); }
  }

  async function testDraft(server?: McpServer): Promise<void> {
    const testingDraft = server ? draftFromServer(server) : draft;
    if (!testingDraft || disabled) return;
    const currentEpoch = epoch.current; setAction(server ? `test:${server.id}` : "test"); setTestResult(null); setFeedback(null);
    try {
      const payload = buildMcpPayload(testingDraft);
      const result = await api.testMcpServer({ ...payload, ...(testingDraft.id ? { server_id: testingDraft.id } : {}) });
      if (currentEpoch !== epoch.current) return;
      if (!result.ok) throw new Error("连接测试未通过，请检查命令 / 地址、密钥和服务日志后重试。");
      setTestResult({ ...result, isDraft: !server });
      setFeedback({ error: false, text: `${result.server_name} 连接成功 · ${Math.round(result.latency_ms)} ms · 发现 ${result.tools.length} 个工具${server ? "。" : "（草稿尚未保存）。"}` });
    } catch (issue) { if (currentEpoch === epoch.current) setFeedback({ error: true, text: safeError(issue, testingDraft) }); }
    finally { if (currentEpoch === epoch.current) setAction(null); }
  }

  async function toggleServer(server: McpServer): Promise<void> {
    if (disabled) return;
    const currentEpoch = epoch.current; setAction(`toggle:${server.id}`); setFeedback(null);
    try {
      const saved = await api.updateMcpServer(server.id, { name: server.name, transport: server.transport, enabled: !server.enabled });
      if (currentEpoch !== epoch.current) return;
      setServers(current => current.map(item => item.id === saved.id ? saved : item)); setCatalog(null);
      setDraft(current => current?.id === saved.id ? { ...current, enabled: saved.enabled } : current);
    } catch (issue) { if (currentEpoch === epoch.current) setFeedback({ error: true, text: formatMcpError(issue) }); }
    finally { if (currentEpoch === epoch.current) setAction(null); }
  }

  async function deleteServer(server: McpServer): Promise<void> {
    if (disabled) return;
    const currentEpoch = epoch.current; setAction(`delete:${server.id}`); setFeedback(null);
    try {
      const result = await api.deleteMcpServer(server.id);
      if (currentEpoch !== epoch.current) return;
      if (!result.deleted) throw new Error("服务未能删除，请刷新列表后重试。");
      setServers(current => current.filter(item => item.id !== server.id)); setDeleteId(null); setCatalog(null); setTestResult(null);
      if (draft?.id === server.id) setDraft(null);
      setFeedback({ error: false, text: `${server.name} 已删除。` });
    } catch (issue) { if (currentEpoch === epoch.current) setFeedback({ error: true, text: formatMcpError(issue) }); }
    finally { if (currentEpoch === epoch.current) setAction(null); }
  }

  async function activatePreset(preset: McpPreset): Promise<void> {
    if (disabled) return;
    if (preset.transport !== "stdio") {
      openDraft(draftFromPreset(preset));
      setFeedback({ error: false, text: `${preset.name} 预设已填入下方，请填写实际服务地址后测试保存。` });
      return;
    }
    const existing = servers.find(item => item.transport === "stdio" && item.command === preset.command && JSON.stringify(item.args) === JSON.stringify(preset.args));
    const currentEpoch = epoch.current; setAction(`preset:${preset.id}`); setFeedback({ error: false, text: `正在一键安装并测试 ${preset.name}（首次下载可能需要 10~30 秒）…` }); setTestResult(null);
    try {
      let target = existing;
      if (!target) {
        target = await api.createMcpServer({
          name: preset.name, transport: preset.transport, enabled: true, command: preset.command, args: preset.args,
          url: "", timeout_seconds: preset.timeout_seconds, allowed_tools: preset.allowed_tools, description: preset.description,
        });
        if (currentEpoch !== epoch.current) return;
        setServers(current => [...current, target!]);
      } else if (!target.enabled) {
        target = await api.updateMcpServer(target.id, { name: target.name, transport: target.transport, enabled: true });
        if (currentEpoch !== epoch.current) return;
        setServers(current => current.map(item => item.id === target!.id ? target! : item));
      }
      const result = await api.testMcpServer({ server_id: target.id, name: target.name, transport: target.transport });
      if (currentEpoch !== epoch.current) return;
      setDraft(null); setCatalog(null);
      setTestResult({ ...result, isDraft: false });
      setFeedback({ error: false, text: `${target.name} 已自动启用并验证可用，共发现 ${result.tools.length} 项完整工具。` });
    } catch (issue) {
      if (currentEpoch === epoch.current) setFeedback({ error: true, text: formatMcpError(issue) });
    } finally {
      if (currentEpoch === epoch.current) setAction(null);
    }
  }

  async function refreshTools(): Promise<void> {
    if (disabled) return;
    const currentEpoch = epoch.current; setAction("tools"); setFeedback(null);
    try {
      const result = await api.getMcpTools(true);
      if (currentEpoch !== epoch.current) return;
      setCatalog(result.tools ?? []); setCatalogErrors(result.errors ?? []);
    } catch (issue) { if (currentEpoch === epoch.current) setFeedback({ error: true, text: formatMcpError(issue) }); }
    finally { if (currentEpoch === epoch.current) setAction(null); }
  }

  const toggleTool = (name: string) => {
    if (!draft || disabled) return;
    const current = parseAllowedTools(draft.allowedToolsText);
    setDraft({ ...draft, allowedToolsText: (current.includes(name) ? current.filter(item => item !== name) : [...current, name]).join(", ") });
  };

  return <section className="settings-section panel mcp-settings" aria-labelledby="mcp-settings-heading">
    <div className="section-title-row"><div><h2 id="mcp-settings-heading"><Globe2 size={18} />外部工具 · MCP</h2><p>让影伴按需查资料、核对影视信息。仅连接你信任的工具服务。</p></div><div className="mcp-row-actions"><button type="button" className="icon-button" aria-label="刷新 MCP 服务列表" disabled={disabled} onClick={() => { setCatalog(null); void reload(epoch.current); }}><RefreshCw size={15} /></button><button type="button" className="button button-secondary" disabled={disabled} onClick={() => openDraft(emptyDraft())}><Plus size={14} />添加服务</button></div></div>
    <div className="mcp-builtin"><ShieldCheck size={15} /><strong>影视片库检索 · TMDB / 豆瓣</strong><span>内置 · 常开</span></div>
    {!serviceConnected && <div className="mcp-feedback" role="note"><AlertTriangle size={15} /><span>影伴服务尚未连接。请先在「影伴服务与鉴权」中连接服务，再管理外部工具。</span></div>}
    {presets.length > 0 && <div className="mcp-presets"><span className="mcp-hint">内置预设：Stdio 工具点击即一键添加、启用并测试完整工具集；HTTP 服务填入地址后保存。</span>{presets.map(preset => <button key={preset.id} type="button" className="mcp-preset-button" disabled={disabled} onClick={() => void activatePreset(preset)}><Plus size={15} /><span>{action === `preset:${preset.id}` ? `正在安装并测试 ${preset.name}…` : (preset.id.includes("dsh-free-search") || preset.args?.includes("dsh-free-search-mcp") ? "一键安装并启用 DSH 免费联网搜索（15 项完整工具）" : `使用模板：${preset.name}`)}<small>{preset.description || "使用推荐配置连接此工具"}</small></span></button>)}</div>}
    <div className="mcp-server-list" aria-busy={loading}>{loading ? <p className="mcp-empty" role="status">正在载入 MCP 服务与预设…</p> : servers.length === 0 ? <p className="mcp-empty">尚未添加外部工具。可选择上方预设，或添加自己的 Stdio / HTTP 服务。</p> : servers.map(server => <article className="mcp-server-row" key={server.id}>
      <div className="mcp-server-main"><div className="mcp-server-title"><Server size={14} /><strong>{server.name}</strong><span className="mcp-transport">{server.transport === "stdio" ? "Stdio" : "HTTP"}</span></div>{server.description && <p>{server.description}</p>}<div className="mcp-secret-indicators">{Object.entries(server.env_masked ?? {}).map(([key, masked]) => <span key={`env:${key}`}><KeyRound size={11} />{key} · {masked || "已保存"}</span>)}{Object.entries(server.headers_masked ?? {}).map(([key, masked]) => <span key={`header:${key}`}><KeyRound size={11} />{key} · {masked || "已保存"}</span>)}</div></div>
      <div className="mcp-row-actions"><button type="button" role="switch" aria-checked={server.enabled} aria-label={`${server.enabled ? "停用" : "启用"} ${server.name}`} className={server.enabled ? "mcp-switch enabled" : "mcp-switch"} disabled={disabled} onClick={() => void toggleServer(server)}><i /><span>{server.enabled ? "已启用" : "已停用"}</span></button><button type="button" className="text-button" disabled={disabled} onClick={() => void testDraft(server)}>{action === `test:${server.id}` ? "测试中…" : "测试"}</button><button type="button" className="text-button" disabled={disabled} onClick={() => openDraft(draftFromServer(server))}>编辑</button><button type="button" className="icon-button danger" disabled={disabled} aria-label={`删除 ${server.name}`} onClick={() => setDeleteId(deleteId === server.id ? null : server.id)}><Trash2 size={13} /></button></div>
      {deleteId === server.id && <div className="mcp-delete-confirm"><span>删除 {server.name}？已存密钥也会一并移除。</span><button type="button" className="text-button" disabled={disabled} onClick={() => void deleteServer(server)}>确认删除</button><button type="button" className="text-button" disabled={disabled} onClick={() => setDeleteId(null)}>取消</button></div>}
    </article>)}</div>
    {draft && <McpServerEditor draft={draft} onChange={changeDraft} onSave={() => void saveDraft()} onTest={() => void testDraft()} onCancel={() => { setDraft(null); setTestResult(null); setFeedback(null); }} busy={disabled} testing={action === "test"} />}
    {feedback && <div className={feedback.error ? "mcp-feedback error" : "mcp-feedback success"} role={feedback.error ? "alert" : "status"}>{feedback.error ? <AlertTriangle size={15} /> : <CheckCircle2 size={15} />}<span>{feedback.text}</span><button type="button" className="mcp-dismiss" aria-label="关闭 MCP 提示" onClick={() => setFeedback(null)}><X size={13} /></button></div>}
    {testResult && <McpConnectionPreview result={testResult} draft={draft} onToggle={toggleTool} disabled={disabled} />}
    <div className="mcp-catalog-actions"><span className="mcp-hint">查看内置工具与已启用服务当前提供的工具。</span><button type="button" className="text-button" disabled={disabled} onClick={() => void refreshTools()}><RefreshCw size={12} />{action === "tools" ? "正在发现工具…" : "刷新可用工具"}</button></div>
    {catalog !== null && <div className="mcp-preview"><h3>当前可用工具 · {catalog.length}</h3>{catalog.length ? <ToolPreview tools={catalog} /> : <p className="mcp-empty">暂未发现可用工具，请检查服务是否已启用并测试连接。</p>}{catalogErrors.map(error => <div key={error.server_id} className="mcp-feedback error" role="alert"><AlertTriangle size={13} /><span>{error.server_name}：{error.detail}</span></div>)}</div>}
  </section>;
}
