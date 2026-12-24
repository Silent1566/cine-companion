import { buildAuthHeaders, normalizeModelBaseUrl, type AvatarAsset, type ChatProviderUpdate } from "./client";
import type { VerifiedChatModel } from "../stores/appStore";

export interface CineCompanionHealth {
  version: string;
  status: "ok";
  auth_required: boolean;
  capabilities: {
    sqlite: boolean;
    fts5?: boolean;
    tts_ready?: boolean;
    chat_configured?: boolean;
    [key: string]: boolean | undefined;
  };
}

export interface ChatSlotDraft {
  provider: string;
  base_url: string;
  model: string;
  api_key: string;
  clear_api_key: boolean;
}

export interface SavedChatSlot {
  base_url: string;
  has_api_key: boolean;
}

export interface SavedChatConfig extends SavedChatSlot {
  provider: string;
  model: string;
  api_key_masked: string;
  configured: boolean;
}

export interface ChatDraftState {
  draft: ChatSlotDraft;
  keyBoundBaseUrl: string;
}

export interface ChatDraftChangeResult extends ChatDraftState {
  clearedDraftKey: boolean;
}

export interface ServiceVerifyOptions {
  draftBaseUrl: string;
  draftToken: string;
  currentBaseUrl: string;
  currentToken?: string;
  tokenChanged?: boolean;
  fetchImpl?: typeof fetch;
}

export interface ServiceVerifyResult {
  baseUrl: string;
  token: string;
  health: CineCompanionHealth;
}

export interface AvatarDisplayMeta {
  badge: string;
  subtitle: string;
  shortTag: string;
}

export function normalizeModelBaseUrlSafe(value: string): string {
  try {
    return normalizeModelBaseUrl(value);
  } catch {
    return "";
  }
}

export function isSameModelTarget(draftBaseUrl: string, savedBaseUrl: string): boolean {
  const normalizedDraft = normalizeModelBaseUrlSafe(draftBaseUrl);
  const normalizedSaved = normalizeModelBaseUrlSafe(savedBaseUrl);
  return Boolean(normalizedDraft) && Boolean(normalizedSaved) && normalizedDraft === normalizedSaved;
}

export function buildChatSlotPayload(draft: ChatSlotDraft, saved: SavedChatSlot): ChatProviderUpdate {
  const provider = draft.provider.trim() || "openai";
  const base_url = normalizeModelBaseUrl(draft.base_url);
  const model = draft.model.trim();
  if (!model) {
    throw new Error("请填写模型 ID（例如 gpt-4o-mini、qwen2.5 或网关提供的模型名称）。");
  }

  const trimmedKey = draft.api_key.trim();
  const savedNormalized = normalizeModelBaseUrlSafe(saved.base_url);
  const sameTarget = Boolean(savedNormalized) && savedNormalized === base_url;

  if (draft.clear_api_key) {
    return { slot: "chat", provider, base_url, model, api_key: "" };
  }
  if (trimmedKey) {
    return { slot: "chat", provider, base_url, model, api_key: trimmedKey };
  }
  if (saved.has_api_key) {
    if (sameTarget) {
      return { slot: "chat", provider, base_url, model };
    }
    throw new Error(
      "模型接口地址已更换。为防止密钥泄露，不会自动沿用旧密钥；请重新输入新地址的 API Key，或勾选「此地址无需密钥（清空旧密钥）」。"
    );
  }
  return { slot: "chat", provider, base_url, model, api_key: "" };
}

export function areChatPayloadsEqual(a: ChatProviderUpdate | null, b: ChatProviderUpdate | null): boolean {
  if (!a || !b) return false;
  return (
    a.slot === b.slot &&
    a.provider === b.provider &&
    a.base_url === b.base_url &&
    a.model === b.model &&
    a.api_key === b.api_key
  );
}

export function isPayloadMatchingSavedConfig(payload: ChatProviderUpdate, saved: SavedChatConfig): boolean {
  if (!saved.configured) return false;
  const savedProvider = saved.provider.trim() || "openai";
  const savedBaseUrl = normalizeModelBaseUrlSafe(saved.base_url);
  const savedModel = saved.model.trim();
  if (!savedBaseUrl || !savedModel) return false;
  if (payload.provider !== savedProvider || payload.base_url !== savedBaseUrl || payload.model !== savedModel) {
    return false;
  }
  if (saved.has_api_key) {
    // Must be reusing the saved key (api_key omitted), never a newly typed key or explicit clear.
    return payload.api_key === undefined;
  }
  return payload.api_key === undefined || payload.api_key === "";
}

export function matchesSavedVerification(
  verified: VerifiedChatModel | null,
  saved: SavedChatConfig,
  serviceBaseUrl: string
): boolean {
  if (!verified || !saved.configured) return false;
  const savedProvider = saved.provider.trim() || "openai";
  const savedBaseUrl = normalizeModelBaseUrlSafe(saved.base_url);
  const savedModel = saved.model.trim();
  return (
    verified.serviceBaseUrl === serviceBaseUrl &&
    verified.provider === savedProvider &&
    Boolean(savedBaseUrl) &&
    verified.baseUrl === savedBaseUrl &&
    verified.model === savedModel &&
    verified.hasApiKey === saved.has_api_key &&
    verified.apiKeyMasked === saved.api_key_masked
  );
}

export function applyChatDraftChange(state: ChatDraftState, patch: Partial<ChatSlotDraft>): ChatDraftChangeResult {
  const nextDraft: ChatSlotDraft = { ...state.draft, ...patch };
  let keyBoundBaseUrl = state.keyBoundBaseUrl;
  let clearedDraftKey = false;

  if (patch.clear_api_key === true) {
    nextDraft.api_key = "";
    keyBoundBaseUrl = "";
    return { draft: nextDraft, keyBoundBaseUrl, clearedDraftKey };
  }

  if (patch.api_key !== undefined) {
    if (patch.api_key.trim().length > 0) {
      keyBoundBaseUrl = normalizeModelBaseUrlSafe(nextDraft.base_url);
    } else {
      keyBoundBaseUrl = "";
    }
    return { draft: nextDraft, keyBoundBaseUrl, clearedDraftKey };
  }

  if (patch.base_url !== undefined && state.draft.api_key.trim().length > 0) {
    const nextNormalized = normalizeModelBaseUrlSafe(patch.base_url);
    if (state.keyBoundBaseUrl) {
      if (nextNormalized !== state.keyBoundBaseUrl) {
        nextDraft.api_key = "";
        keyBoundBaseUrl = "";
        clearedDraftKey = true;
      }
    } else if (nextNormalized) {
      keyBoundBaseUrl = nextNormalized;
    }
  }

  return { draft: nextDraft, keyBoundBaseUrl, clearedDraftKey };
}

export function canSubmitChatActions(state: {
  serviceStatus: "checking" | "connected" | "disconnected";
  configLoaded: boolean;
  serviceBusy: boolean;
  chatBusy: boolean;
}): boolean {
  return state.serviceStatus === "connected" && state.configLoaded && !state.serviceBusy && !state.chatBusy;
}

export function normalizeServiceBaseUrl(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  if (trimmed.includes("?") || trimmed.includes("#")) {
    throw new Error("影伴服务地址不能包含查询参数或片段（? / #）。");
  }
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    throw new Error("影伴服务地址格式不正确。请留空使用同源，或填写 http:// / https:// 开头的影伴服务地址。");
  }
  const schemeIndex = trimmed.indexOf("://");
  const authority = schemeIndex >= 0 ? trimmed.slice(schemeIndex + 3).split("/")[0] : "";
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || authority.includes("@") || url.search || url.hash) {
    throw new Error("影伴服务地址仅支持 http(s)，且不能包含认证信息、查询参数或片段。");
  }
  const path = url.pathname.replace(/\/+$/, "");
  return `${url.origin}${path}`;
}

function normalizeServiceBaseUrlSafe(value: string): string {
  try {
    return normalizeServiceBaseUrl(value);
  } catch {
    return value.trim().replace(/\/+$/, "");
  }
}

export function isCineCompanionHealth(data: unknown): data is CineCompanionHealth {
  if (!data || typeof data !== "object") return false;
  const record = data as Record<string, unknown>;
  if (record.status !== "ok") return false;
  if (typeof record.version !== "string" || !record.version.trim()) return false;
  if (typeof record.auth_required !== "boolean") return false;
  if (!record.capabilities || typeof record.capabilities !== "object") return false;
  const caps = record.capabilities as Record<string, unknown>;
  return typeof caps.sqlite === "boolean";
}

export async function verifyCineCompanionService(options: ServiceVerifyOptions): Promise<ServiceVerifyResult> {
  const targetBase = normalizeServiceBaseUrl(options.draftBaseUrl);
  const currentBase = normalizeServiceBaseUrlSafe(options.currentBaseUrl);
  const sameTarget = targetBase === currentBase;
  const fetchFn = options.fetchImpl ?? fetch;

  const candidateToken = options.draftToken.trim();
  const storedToken = (options.currentToken ?? "").trim();
  const effectiveToken =
    !sameTarget && !options.tokenChanged && storedToken && candidateToken === storedToken
      ? ""
      : candidateToken;

  // Step 1: Always probe /api/v1/health anonymously without sending any Token.
  let healthResp: Response;
  try {
    healthResp = await fetchFn(`${targetBase}/api/v1/health`, { method: "GET" });
  } catch {
    throw new Error(
      "无法连接到该影伴服务地址（网络不可达或跨域被拒）。如果你要配置大模型网关，请填在上方「对话模型」区域；影伴服务通常点击「恢复同源」保持留空即可。"
    );
  }

  let healthData: unknown = null;
  try {
    healthData = await healthResp.json();
  } catch {
    healthData = null;
  }

  if (!healthResp.ok || !isCineCompanionHealth(healthData)) {
    throw new Error(
      "该地址返回的不是影伴服务健康响应（/api/v1/health 校验未通过）。请确认没有把大模型网关地址填进影伴服务；如需连接当前页面所在服务，请点击「恢复同源」。"
    );
  }

  // Step 2: Only after confirming CineCompanion health, verify auth if needed.
  if (!sameTarget && healthData.auth_required && !effectiveToken) {
    throw new Error(
      "已确认为影伴服务，但该地址开启了访问鉴权。更换服务地址不会自动转发旧 Token，请输入新服务的影伴访问 Token 后重试。"
    );
  }

  let authResp: Response;
  try {
    authResp = await fetchFn(`${targetBase}/api/v1/auth/check`, {
      method: "GET",
      headers: buildAuthHeaders(effectiveToken),
    });
  } catch {
    throw new Error("影伴健康检查已通过，但鉴权验证请求失败，请检查网络连接后重试。");
  }

  if (authResp.status === 401 || authResp.status === 403) {
    throw new Error(
      "影伴访问 Token 校验未通过（401）。请确认这里填写的是影伴服务的访问 Token，而不是大模型网关的 API Key。"
    );
  }
  if (!authResp.ok) {
    let detail = `影伴鉴权接口返回异常（${authResp.status}）。`;
    try {
      const errBody = await authResp.json() as { detail?: string; message?: string };
      if (errBody.detail || errBody.message) detail = errBody.detail ?? errBody.message ?? detail;
    } catch { /* non-JSON */ }
    throw new Error(detail);
  }

  let authData: { ok?: boolean } | null = null;
  try {
    authData = await authResp.json() as { ok?: boolean };
  } catch {
    authData = null;
  }
  if (!authData?.ok) {
    throw new Error("影伴鉴权响应格式异常，已保留原有服务设置。");
  }

  return { baseUrl: targetBase, token: effectiveToken, health: healthData };
}

const BUILTIN_AVATAR_META: Record<string, AvatarDisplayMeta> = {
  "builtin-default-3d": {
    badge: "内置 · 女主",
    subtitle: "女性日系动画半身像 · 小影默认形象",
    shortTag: "女",
  },
  "builtin-male": {
    badge: "内置 · 男主",
    subtitle: "男性日系动画半身像 · 阿澈默认形象",
    shortTag: "男",
  },
  "builtin-pet": {
    badge: "内置 · 萌宠",
    subtitle: "橘白猫萌宠形象 · 栗子默认形象",
    shortTag: "宠",
  },
};

export function describeAvatarAsset(asset: AvatarAsset): AvatarDisplayMeta {
  if (asset.is_builtin) {
    return BUILTIN_AVATAR_META[asset.id] ?? {
      badge: "内置形象",
      subtitle: "内置程序化形象",
      shortTag: "内",
    };
  }
  if (asset.format === "vrm") {
    return { badge: "自定义 · VRM", subtitle: "VRM 3D 模型", shortTag: "3D" };
  }
  if (asset.format === "live2d") {
    return { badge: "自定义 · Live2D", subtitle: "Live2D 素材包", shortTag: "2D" };
  }
  return { badge: "自定义形象", subtitle: "程序化形象", shortTag: "自" };
}
