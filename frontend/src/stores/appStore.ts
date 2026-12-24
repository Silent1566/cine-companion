import { create } from "zustand";
import { configureClient, type AvatarCommand, type Persona } from "../api/client";

export type ChatRole = "user" | "assistant" | "system" | "danmaku";
export interface ChatMessage { id: string; role: ChatRole; content: string; emotion?: string; createdAt?: number }
export type PageId = "companion" | "cine" | "memories" | "settings";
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

export function appendChatDelta(messages: ChatMessage[], turnId: string, delta: string): ChatMessage[] {
  if (!delta) return messages;
  const index = messages.findIndex(message => message.id === turnId && message.role === "assistant");
  if (index < 0) return [...messages, { id: turnId, role: "assistant", content: delta, createdAt: Date.now() }];
  return messages.map((message, i) => i === index ? { ...message, content: message.content + delta } : message);
}

export function applyAvatarCommand(command: AvatarCommand): AvatarCommand {
  return { ...command, intensity: Math.max(0, Math.min(1, Number.isFinite(command.intensity) ? command.intensity : 0.5)) };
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
  connected: boolean; ttsEnabled: boolean; banner: string | null;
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
  setAvatarCommand: (command: AvatarCommand) => void;
  setMouthOpen: (value: number) => void;
  setConnected: (value: boolean) => void;
  setTtsEnabled: (value: boolean) => void;
  setBanner: (message: string | null) => void;
}

export const useAppStore = create<AppState>((set, get) => ({
  ...storedSettings, authenticated: null, serviceInfo: null, chatModelVerified: null, page: "companion", personas: [], activePersonaId: null, messages: [],
  avatarCommand: { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false },
  mouthOpen: 0, connected: false, ttsEnabled: true, banner: null,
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
      ...(switchedHost ? { serviceInfo: null, chatModelVerified: null } : { serviceInfo: state.serviceInfo, chatModelVerified: state.chatModelVerified }),
    }));
  },
  setAuthenticated: authenticated => set({ authenticated }),
  setServiceInfo: serviceInfo => set({ serviceInfo }),
  setChatModelVerified: chatModelVerified => set({ chatModelVerified }),
  setPage: page => set({ page }),
  setPersonas: personas => {
    const active = get().activePersonaId;
    set({ personas, activePersonaId: active && personas.some(persona => persona.id === active) ? active : personas[0]?.id ?? null });
  },
  selectPersona: activePersonaId => set({ activePersonaId, messages: [] }),
  appendMessage: message => set(state => ({ messages: [...state.messages, message] })),
  appendDelta: (turnId, delta) => set(state => ({ messages: appendChatDelta(state.messages, turnId, delta) })),
  finishTurn: (turnId, text, emotion) => set(state => {
    const exists = state.messages.some(message => message.id === turnId && message.role === "assistant");
    const messages = exists ? state.messages.map(message => message.id === turnId && message.role === "assistant" ? { ...message, content: text, emotion } : message) : [...state.messages, { id: turnId, role: "assistant" as const, content: text, emotion, createdAt: Date.now() }];
    return { messages, avatarCommand: { ...state.avatarCommand, speaking: false, emotion: (emotion as AvatarCommand["emotion"] | undefined) ?? state.avatarCommand.emotion } };
  }),
  setAvatarCommand: command => set({ avatarCommand: applyAvatarCommand(command) }),
  setMouthOpen: value => set({ mouthOpen: Math.max(0, Math.min(1, value)) }),
  setConnected: connected => set({ connected }),
  setTtsEnabled: ttsEnabled => set({ ttsEnabled }),
  setBanner: banner => set({ banner }),
}));
