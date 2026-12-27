import type { ModelAssociation } from "./modelAssociation";
import type { ProactiveMode, WatchSession, WatchSessionCreatePayload, WatchSessionEndPayload, WatchSessionEndResponse, WatchStatus } from "./watchTypes";
export type * from "./watchTypes";
import type { InstalledPlugin, LocalAiDiagnostics, LocalAiStatusResponse, LocalInstallJob, PluginCatalogItem } from "./ecosystemTypes";
export type * from "./ecosystemTypes";

export type AvatarEmotion = "neutral" | "happy" | "amused" | "surprised" | "thinking" | "touched" | "annoyed" | "sleepy";

export interface AvatarCommand {
  emotion: AvatarEmotion;
  intensity: number;
  gesture: string;
  look_at: string;
  speaking: boolean;
}

export interface WsEnvelope<T extends Record<string, unknown> = Record<string, unknown>> {
  type: string;
  id: string;
  ts: number;
  payload: T;
}

export interface SourceRef { site_key: string; vod_id: string }
export interface MediaRef {
  media_key: string;
  media_type: "movie" | "tv";
  title: string;
  original_title?: string | null;
  year?: number | null;
  tmdb_id?: number | null;
  imdb_id?: string | null;
  douban_id?: string | null;
  season?: number | null;
  episode?: number | null;
  source_ref?: SourceRef | null;
}

export interface Persona {
  id: string; name: string; tagline: string; system_persona: string; speaking_style: string;
  watch_chattiness: "quiet" | "balanced" | "chatty"; user_nickname: string;
  avatar_asset_id: string; tts_voice: string; bond_stage?: string;
}
export interface AvatarAsset {
  id: string; name: string; format: "vrm" | "live2d" | "builtin_procedural";
  entry_path: string; is_builtin: boolean; expression_map: Record<string, string>;
}
export interface Memory {
  id: string; persona_id: string; kind: string; summary: string; detail: string;
  media_ref_key?: string | null; importance: number; created_at?: string;
}
export interface Diary {
  id: string; title: string; episode_label?: string | null; watched_date?: string | null;
  summary?: string | null; highlights?: unknown; user_rating?: number | null;
  companion_rating?: number | null; companion_review?: string | null; media_ref?: MediaRef | null;
}
export interface MediaItem extends MediaRef {
  poster_url?: string | null; overview?: string; genres?: string[]; watch_status?: string;
  external_ratings?: Record<string, number | string | null>;
}
export interface ProviderConfig {
  association?: ModelAssociation;
  capabilities?: string[];
  capability_source?: "known" | "unknown";
  slot: string; provider?: string | null; base_url?: string | null; model?: string | null;
  api_key_masked?: string; has_api_key?: boolean; options?: Record<string, unknown> | null;
}

export interface ChatProviderUpdate { slot: "chat"; provider: string; base_url: string; model: string; api_key?: string }

export type McpTransport = "stdio" | "streamable_http";
export interface McpPreset {
  id: string; name: string; transport: McpTransport; command: string; args: string[]; url: string;
  timeout_seconds: number; allowed_tools: string[]; description: string; docs_url: string;
}
export interface McpServer {
  id: string; name: string; transport: McpTransport; enabled: boolean; command: string; args: string[];
  env_keys: string[]; env_masked: Record<string, string>; url: string;
  header_keys: string[]; headers_masked: Record<string, string>;
  timeout_seconds: number; allowed_tools: string[]; description: string;
}
export interface McpToolSpec {
  qualified_name: string; name: string; server_id: string; server_name: string; description: string;
  input_schema: Record<string, unknown>; is_builtin: boolean;
}
export interface McpServerInput {
  id?: string; name: string; transport: McpTransport; enabled?: boolean; command?: string; args?: string[];
  env?: Record<string, string>; url?: string; headers?: Record<string, string>;
  timeout_seconds?: number; allowed_tools?: string[]; description?: string;
}
export interface McpServerUpdate extends McpServerInput {
  remove_env_keys?: string[]; clear_env?: boolean; remove_header_keys?: string[]; clear_headers?: boolean;
}
export interface McpTestResult { ok: boolean; server_name: string; latency_ms: number; tools: McpToolSpec[] }
export interface ToolCall {
  turn_id: string; call_id: string; tool_name: string; server_name: string;
  status: "running" | "done" | "error"; summary?: string; duration_ms?: number;
}

export function normalizeModelBaseUrl(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) throw new Error("请填写模型接口地址。");
  if (trimmed.includes("?") || trimmed.includes("#")) {
    throw new Error("模型地址不能包含查询参数或片段（? / #）。");
  }
  let url: URL;
  try { url = new URL(trimmed); } catch { throw new Error("模型地址格式不正确，请填写 http:// 或 https:// 地址。"); }
  const schemeIndex = trimmed.indexOf("://");
  const authority = schemeIndex >= 0 ? trimmed.slice(schemeIndex + 3).split("/")[0] : "";
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || authority.includes("@") || url.search || url.hash) {
    throw new Error("模型地址仅支持 http(s)，且不能包含认证信息、查询参数或片段。");
  }
  let path = url.pathname.replace(/\/+$/, "");
  if (path.toLowerCase().endsWith("/chat/completions")) {
    path = path.slice(0, -"/chat/completions".length).replace(/\/+$/, "");
  }
  if (!path) path = "/v1";
  return `${url.origin}${path}`;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); this.name = "ApiError"; }
}

let clientConfig = { baseUrl: "", token: "" };

export function configureClient(baseUrl: string, token: string): void {
  clientConfig = { baseUrl: baseUrl.trim().replace(/\/+$/, ""), token: token.trim() };
}

export function buildAuthHeaders(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function normalizedBase(baseUrl: string): string {
  return baseUrl.trim().replace(/\/+$/, "");
}

export function buildWsUrl(baseUrl: string, personaId: string, token: string): string {
  const base = normalizedBase(baseUrl) || (typeof window !== "undefined" ? `${window.location.protocol}//${window.location.host}` : "http://127.0.0.1:8765");
  const wsBase = base.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
  const url = `${wsBase}/ws/v1/session/${encodeURIComponent(personaId)}`;
  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
}

export function buildWatchRoomWsUrl(baseUrl: string, watchSessionId: string, token: string): string {
  const base = normalizedBase(baseUrl) || (typeof window !== "undefined" ? `${window.location.protocol}//${window.location.host}` : "http://127.0.0.1:8765");
  const wsBase = base.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:");
  const url = `${wsBase}/ws/v1/watch/room/${encodeURIComponent(watchSessionId)}`;
  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
}

export interface WatchSessionListQuery {
  persona_id?: string;
  status?: WatchStatus;
  limit?: number;
}

export interface WatchSessionUpdatePayload {
  proactive_mode?: ProactiveMode;
  status?: "active" | "paused";
  persona_ids?: string[];
}

export function buildAvatarFileUrl(baseUrl: string, assetId: string, filePath: string, token = ""): string {
  const base = normalizedBase(baseUrl);
  const encodedPath = filePath.split("/").filter(Boolean).map(encodeURIComponent).join("/");
  const url = `${base}/api/v1/avatars/${encodeURIComponent(assetId)}/files/${encodedPath}`;
  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
}

export function createWsEnvelope<T extends Record<string, unknown>>(type: string, payload: T, id?: string, ts = Date.now() / 1000): WsEnvelope<T> {
  const messageId = id ?? (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);
  return { type, id: messageId, ts, payload };
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const base = normalizedBase(clientConfig.baseUrl);
  const headers = new Headers(init.headers);
  for (const [name, value] of Object.entries(buildAuthHeaders(clientConfig.token))) headers.set(name, value);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${base}${path.startsWith("/") ? path : `/${path}`}`, { ...init, headers });
  } catch {
    throw new Error("无法连接到影伴服务，请确认影伴后端正在运行，并检查配置中心的影伴服务地址（默认留空使用同源）。");
  }
  if (!response.ok) {
    let message = `请求失败（${response.status}）`;
    try { const data = await response.json() as { detail?: string; message?: string }; message = data.detail ?? data.message ?? message; } catch { /* response may be non-JSON */ }
    throw new ApiError(message, response.status);
  }
  if (response.status === 204) return undefined as T;
  const contentType = response.headers.get("content-type") ?? "";
  return contentType.includes("application/json") ? await response.json() as T : await response.blob() as T;
}

export const api = {
  request,
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
  getMcpPresets: () => request<{ presets: McpPreset[] }>("/api/v1/mcp/presets"),
  getMcpServers: () => request<{ servers: McpServer[]; builtin_tools: McpToolSpec[] }>("/api/v1/mcp/servers"),
  createMcpServer: (body: McpServerInput) => request<McpServer>("/api/v1/mcp/servers", { method: "POST", body: JSON.stringify(body) }),
  updateMcpServer: (id: string, body: McpServerUpdate) => request<McpServer>(`/api/v1/mcp/servers/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteMcpServer: (id: string) => request<{ deleted: boolean; id: string }>(`/api/v1/mcp/servers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  testMcpServer: (body: McpServerUpdate & { server_id?: string }) => request<McpTestResult>("/api/v1/mcp/servers/test", { method: "POST", body: JSON.stringify(body) }),
  getMcpTools: (refresh = true) => request<{ tools: McpToolSpec[]; errors: Array<{ server_id: string; server_name: string; detail: string }> }>(`/api/v1/mcp/tools?refresh=${refresh}`),
  testChatProvider: async (body: ChatProviderUpdate): Promise<{ ok: true; model: string }> => {
    const result = await request<unknown>("/api/v1/config/providers/chat/test", {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (result && typeof result === "object" && !(result instanceof Blob)) {
      const record = result as Record<string, unknown>;
      if (record.ok === true && typeof record.model === "string" && record.model.trim()) {
        return { ok: true, model: record.model.trim() };
      }
      if (typeof record.detail === "string" && record.detail.trim()) {
        throw new Error(record.detail.trim());
      }
    }
    throw new Error("对话模型测试返回异常（未收到有效的 ok 与 model 字段），请检查影伴服务与模型接口配置。");
  },
  put: <T>(path: string, body: unknown) => request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  patch: <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  uploadAvatar: (file: File, name: string) => {
    const form = new FormData(); form.append("file", file); form.append("name", name);
    form.append("format", file.name.toLowerCase().endsWith(".vrm") ? "vrm" : "live2d");
    return request<AvatarAsset>("/api/v1/avatars", { method: "POST", body: form });
  },
  transcribeAudio: (blob: Blob, filename = "recording.webm") => {
    const form = new FormData(); form.append("file", blob, filename);
    return request<{ text: string }>("/api/v1/voice/transcribe", { method: "POST", body: form });
  },
  listWatchSessions: (query?: WatchSessionListQuery) => {
    const params = new URLSearchParams();
    if (query?.persona_id) params.set("persona_id", query.persona_id);
    if (query?.status) params.set("status", query.status);
    if (typeof query?.limit === "number" && Number.isFinite(query.limit)) params.set("limit", String(query.limit));
    const search = params.toString();
    return request<{ sessions: WatchSession[] }>(`/api/v1/watch/sessions${search ? `?${search}` : ""}`);
  },
  createWatchSession: (body: WatchSessionCreatePayload) =>
    request<WatchSession>("/api/v1/watch/sessions", { method: "POST", body: JSON.stringify(body) }),
  getWatchSession: (watchSessionId: string) =>
    request<WatchSession>(`/api/v1/watch/sessions/${encodeURIComponent(watchSessionId)}`),
  updateWatchSession: (watchSessionId: string, body: WatchSessionUpdatePayload) =>
    request<WatchSession>(`/api/v1/watch/sessions/${encodeURIComponent(watchSessionId)}`, { method: "PATCH", body: JSON.stringify(body) }),
  endWatchSession: (watchSessionId: string, body?: WatchSessionEndPayload) =>
    request<WatchSessionEndResponse>(`/api/v1/watch/sessions/${encodeURIComponent(watchSessionId)}/end`, { method: "POST", ...(body === undefined ? {} : { body: JSON.stringify(body) }) }),
  getLocalAiStatus: (refresh = false, signal?: AbortSignal) =>
    request<LocalAiStatusResponse>(`/api/v1/local-ai/status${refresh ? "?refresh=true" : ""}`, { signal }),
  detectLocalAi: () =>
    request<LocalAiStatusResponse>("/api/v1/local-ai/detect", { method: "POST" }),
  getLocalAiDiagnostics: () =>
    request<LocalAiDiagnostics>("/api/v1/local-ai/diagnostics"),
  installLocalModel: (modelId: string) =>
    request<LocalInstallJob>("/api/v1/local-ai/install", { method: "POST", body: JSON.stringify({ model_id: modelId }) }),
  getLocalInstallJob: (jobId: string) =>
    request<LocalInstallJob>(`/api/v1/local-ai/jobs/${encodeURIComponent(jobId)}`),
  activateLocalModel: (body: { model_id: string; slots?: string[]; voice_id?: string; ollama_base_url?: string }) =>
    request<{ activated: boolean; slots: string[]; model_id: string }>("/api/v1/local-ai/activate", { method: "POST", body: JSON.stringify(body) }),
  deleteLocalModel: (modelId: string) =>
    request<{ deleted: boolean; model_id: string }>(`/api/v1/local-ai/models/${encodeURIComponent(modelId)}`, { method: "DELETE" }),
  listPlugins: () =>
    request<{ plugins: InstalledPlugin[]; tool_count: number; hook_count: number }>("/api/v1/plugins"),
  getPluginCatalog: () =>
    request<{ catalog: PluginCatalogItem[] }>("/api/v1/plugins/catalog"),
  installPlugin: (body: { catalog_id?: string; local_dir?: string; enable?: boolean }) =>
    request<InstalledPlugin>("/api/v1/plugins/install", { method: "POST", body: JSON.stringify(body) }),
  uploadPluginZip: (file: File) => {
    const form = new FormData(); form.append("file", file);
    return request<InstalledPlugin>("/api/v1/plugins/upload", { method: "POST", body: form });
  },
  enablePlugin: (pluginId: string) =>
    request<InstalledPlugin>(`/api/v1/plugins/${encodeURIComponent(pluginId)}/enable`, { method: "POST" }),
  disablePlugin: (pluginId: string) =>
    request<InstalledPlugin>(`/api/v1/plugins/${encodeURIComponent(pluginId)}/disable`, { method: "POST" }),
  updatePluginSettings: (pluginId: string, settings: Record<string, unknown>) =>
    request<InstalledPlugin>(`/api/v1/plugins/${encodeURIComponent(pluginId)}/settings`, { method: "PUT", body: JSON.stringify({ settings }) }),
  uninstallPlugin: (pluginId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/v1/plugins/${encodeURIComponent(pluginId)}`, { method: "DELETE" }),
  reloadPlugins: () =>
    request<{ plugins: InstalledPlugin[]; tool_count: number; hook_count: number }>("/api/v1/plugins/reload", { method: "POST" }),
};
