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
  slot: string; provider?: string | null; base_url?: string | null; model?: string | null;
  api_key_masked?: string; has_api_key?: boolean; options?: Record<string, unknown> | null;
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
  const response = await fetch(`${base}${path.startsWith("/") ? path : `/${path}`}`, { ...init, headers });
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
};
