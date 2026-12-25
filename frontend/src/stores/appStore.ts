import { create } from "zustand";
import { configureClient, type AvatarCommand, type Persona, type ToolCall } from "../api/client";
import type { ChatStatusEvent, ChatTurnStage } from "../api/watchTypes";

export type ChatRole = "user" | "assistant" | "system" | "danmaku";
export interface ChatMessage { id: string; role: ChatRole; content: string; emotion?: string; createdAt?: number }
export interface PendingTurn { turnId: string; stage: ChatTurnStage; message: string; startedAt: number }
export type PageId = "companion" | "watch" | "cine" | "memories" | "plugins" | "settings";
export interface ServiceInfo { version: string; authRequired: boolean; chatConfigured: boolean }
export interface VerifiedChatModel {
  serviceBaseUrl: string;
  provider: string;
  baseUrl: string;
  model: string;
  hasApiKey: boolean;
  apiKeyMasked: string;
}
export const SETTINGS_STORAGE_KEY = "cine-companion-settings";
export const TOOLS_ENABLED_STORAGE_KEY = "cinecompanion.tools-enabled";

function readToolsEnabled(): boolean {
  try { return localStorage.getItem(TOOLS_ENABLED_STORAGE_KEY) !== "false"; } catch { return true; }
}

export function appendChatDelta(messages: ChatMessage[], turnId: string, delta: string): ChatMessage[] {
  if (!delta) return messages;
  const index = messages.findIndex(message => message.id === turnId && message.role === "assistant");
  if (index < 0) return [...messages, { id: turnId, role: "assistant", content: delta, createdAt: Date.now() }];
  return messages.map((message, i) => i === index ? { ...message, content: message.content + delta } : message);
}

export function applyAvatarCommand(command: AvatarCommand): AvatarCommand {
  return { ...command, intensity: Math.max(0, Math.min(1, Number.isFinite(command.intensity) ? command.intensity : 0.5)) };
}

export const PENDING_TURN_LABELS: Record<ChatTurnStage, string> = {
  thinking: "正在思考…",
  tooling: "正在核对资料…",
  streaming: "正在整理回复…",
};

export function isChatTurnStage(value: unknown): value is ChatTurnStage {
  return value === "thinking" || value === "tooling" || value === "streaming";
}

export function pendingTurnLabel(stage: ChatTurnStage, message?: string): string {
  const trimmed = typeof message === "string" ? message.trim() : "";
  return trimmed || PENDING_TURN_LABELS[stage];
}

function settleThinkingCommand(command: AvatarCommand, emotion?: string): AvatarCommand {
  const wasThinking = command.emotion === "thinking";
  const nextEmotion = (emotion as AvatarCommand["emotion"] | undefined) ?? (wasThinking ? "neutral" : command.emotion);
  if (!wasThinking && !command.speaking && nextEmotion === command.emotion) return command;
  return {
    ...command,
    emotion: nextEmotion,
    speaking: false,
    ...(wasThinking ? {
      intensity: nextEmotion === "neutral" ? 0.45 : command.intensity,
      gesture: command.gesture === "tilt" ? "none" : command.gesture,
    } : {}),
  };
}

function readStoredSettings(): { baseUrl: string; token: string } {
  try {
    const saved = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (saved) {
      const value = JSON.parse(saved) as { baseUrl?: unknown; token?: unknown };
      const baseUrl = typeof value.baseUrl === "string" ? value.baseUrl.trim().replace(/\/+$/, "") : "";
      const token = typeof value.token === "string" ? value.token.trim() : "";
      return { baseUrl, token };
    }
  } catch { /* storage is optional */ }
  return { baseUrl: "", token: "" };
}
const storedSettings = typeof localStorage === "undefined" ? { baseUrl: "", token: "" } : readStoredSettings();
configureClient(storedSettings.baseUrl, storedSettings.token);

interface AppState {
  baseUrl: string; token: string; authenticated: boolean | null;
  serviceInfo: ServiceInfo | null; chatModelVerified: VerifiedChatModel | null;
  page: PageId; personas: Persona[]; activePersonaId: string | null;
  messages: ChatMessage[]; avatarCommand: AvatarCommand; mouthOpen: number;
  pendingTurn: PendingTurn | null;
  connected: boolean; ttsEnabled: boolean; banner: string | null;
  toolsEnabled: boolean; toolCalls: Record<string, ToolCall[]>;
  setApiSettings: (baseUrl: string, token: string) => void;
  setAuthenticated: (value: boolean | null) => void;
  setServiceInfo: (info: ServiceInfo | null) => void;
  setChatModelVerified: (info: VerifiedChatModel | null) => void;
  setPage: (page: PageId) => void;
  setPersonas: (personas: Persona[]) => void;
  selectPersona: (id: string) => void;
  appendMessage: (message: ChatMessage) => void;
  appendDelta: (turnId: string, delta: string) => void;
  finishTurn: (turnId: string, text: string, emotion?: string) => void;
  beginPendingTurn: (turnId: string, personaName?: string) => void;
  applyChatStatus: (status: ChatStatusEvent) => void;
  markTurnStreaming: (turnId: string) => void;
  clearPendingTurn: () => void;
  setAvatarCommand: (command: AvatarCommand) => void;
  setMouthOpen: (value: number) => void;
  setConnected: (value: boolean) => void;
  setTtsEnabled: (value: boolean) => void;
  setToolsEnabled: (value: boolean) => void;
  updateToolCall: (call: ToolCall) => void;
  setBanner: (message: string | null) => void;
}

export const useAppStore = create<AppState>((set, get) => ({
  ...storedSettings, authenticated: null, serviceInfo: null, chatModelVerified: null, page: "companion", personas: [], activePersonaId: null, messages: [],
  avatarCommand: { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false },
  mouthOpen: 0, pendingTurn: null, connected: false, ttsEnabled: true, banner: null,
  toolsEnabled: readToolsEnabled(), toolCalls: {},
  setApiSettings: (baseUrl, token) => {
    const cleanBase = baseUrl.trim().replace(/\/+$/, "");
    const cleanToken = token.trim();
    const switchedHost = cleanBase !== get().baseUrl;
    configureClient(cleanBase, cleanToken);
    try { localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify({ baseUrl: cleanBase, token: cleanToken })); } catch { /* private browsing */ }
    set(state => ({
      baseUrl: cleanBase,
      token: cleanToken,
      authenticated: null,
      ...(switchedHost ? { serviceInfo: null, chatModelVerified: null, toolCalls: {} } : { serviceInfo: state.serviceInfo, chatModelVerified: state.chatModelVerified }),
    }));
  },
  setAuthenticated: authenticated => set({ authenticated }),
  setServiceInfo: serviceInfo => set({ serviceInfo }),
  setChatModelVerified: chatModelVerified => set({ chatModelVerified }),
  setPage: page => set({ page }),
  setPersonas: personas => {
    const active = get().activePersonaId;
    const nextActive = active && personas.some(persona => persona.id === active) ? active : personas[0]?.id ?? null;
    set(state => ({ personas, activePersonaId: nextActive, ...(nextActive !== active ? { messages: [], toolCalls: {}, pendingTurn: null, avatarCommand: settleThinkingCommand(state.avatarCommand) } : {}) }));
  },
  selectPersona: activePersonaId => set(state => ({ activePersonaId, messages: [], toolCalls: {}, pendingTurn: null, avatarCommand: settleThinkingCommand(state.avatarCommand) })),
  appendMessage: message => set(state => ({ messages: [...state.messages, message] })),
  appendDelta: (turnId, delta) => set(state => ({ messages: appendChatDelta(state.messages, turnId, delta) })),
  finishTurn: (turnId, text, emotion) => set(state => {
    const exists = state.messages.some(message => message.id === turnId && message.role === "assistant");
    const messages = exists ? state.messages.map(message => message.id === turnId && message.role === "assistant" ? { ...message, content: text, emotion } : message) : [...state.messages, { id: turnId, role: "assistant" as const, content: text, emotion, createdAt: Date.now() }];
    return { messages, pendingTurn: null, avatarCommand: settleThinkingCommand(state.avatarCommand, emotion) };
  }),
  beginPendingTurn: (turnId, personaName) => {
    const name = typeof personaName === "string" && personaName.trim() ? personaName.trim() : "影伴";
    set({
      pendingTurn: { turnId, stage: "thinking", message: `${name}正在思考…`, startedAt: Date.now() },
      avatarCommand: { emotion: "thinking", intensity: 0.6, gesture: "tilt", look_at: "user", speaking: false },
    });
  },
  applyChatStatus: status => {
    if (!status || typeof status.turn_id !== "string" || !status.turn_id.trim() || !isChatTurnStage(status.stage)) return;
    const turnId = status.turn_id.trim();
    const message = pendingTurnLabel(status.stage, status.message);
    set(state => {
      const pending = state.pendingTurn;
      if (!pending) return state;
      if (pending.turnId === turnId && pending.stage === status.stage && pending.message === message) return state;
      return { pendingTurn: { ...pending, turnId, stage: status.stage, message } };
    });
  },
  markTurnStreaming: turnId => set(state => {
    const pending = state.pendingTurn;
    if (!pending || !turnId) return state;
    if (pending.turnId === turnId && pending.stage === "streaming") return state;
    return { pendingTurn: { ...pending, turnId, stage: "streaming", message: pending.stage === "streaming" ? pending.message : pendingTurnLabel("streaming") } };
  }),
  clearPendingTurn: () => set(state => {
    if (!state.pendingTurn && state.avatarCommand.emotion !== "thinking") return state;
    return { pendingTurn: null, avatarCommand: settleThinkingCommand(state.avatarCommand) };
  }),
  setAvatarCommand: command => set({ avatarCommand: applyAvatarCommand(command) }),
  setMouthOpen: value => set({ mouthOpen: Math.max(0, Math.min(1, value)) }),
  setConnected: connected => set(state => connected ? { connected } : { connected, pendingTurn: null, mouthOpen: 0, avatarCommand: settleThinkingCommand(state.avatarCommand) }),
  setTtsEnabled: ttsEnabled => set({ ttsEnabled }),
  setToolsEnabled: toolsEnabled => {
    try { localStorage.setItem(TOOLS_ENABLED_STORAGE_KEY, String(toolsEnabled)); } catch { /* storage is optional; no tool data or secrets are persisted */ }
    set({ toolsEnabled });
  },
  updateToolCall: call => {
    if (!call || typeof call.turn_id !== "string" || !call.turn_id || typeof call.call_id !== "string" || !call.call_id
      || typeof call.tool_name !== "string" || typeof call.server_name !== "string"
      || !["running", "done", "error"].includes(call.status)) return;
    set(state => {
      const previous = state.toolCalls[call.turn_id] ?? [];
      const index = previous.findIndex(item => item.call_id === call.call_id);
      if (index >= 0 && previous[index].status !== "running" && call.status === "running") return state;
      const nextCall: ToolCall = {
        ...previous[index], turn_id: call.turn_id, call_id: call.call_id, tool_name: call.tool_name,
        server_name: call.server_name, status: call.status,
        ...(typeof call.summary === "string" ? { summary: call.summary } : {}),
        ...(typeof call.duration_ms === "number" && Number.isFinite(call.duration_ms) ? { duration_ms: Math.max(0, call.duration_ms) } : {}),
      };
      const calls = index < 0 ? [...previous, nextCall] : previous.map((item, i) => i === index ? nextCall : item);
      const entries = Object.entries(state.toolCalls).filter(([turnId]) => turnId !== call.turn_id);
      return { toolCalls: Object.fromEntries([...entries, [call.turn_id, calls.slice(-12)]].slice(-24)) };
    });
  },
  setBanner: banner => set({ banner }),
}));
