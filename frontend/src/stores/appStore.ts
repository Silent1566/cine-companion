import { create } from "zustand";
import { configureClient, type AvatarCommand, type Persona } from "../api/client";

export type ChatRole = "user" | "assistant" | "system" | "danmaku";
export interface ChatMessage { id: string; role: ChatRole; content: string; emotion?: string; createdAt?: number }
export type PageId = "companion" | "cine" | "memories" | "settings";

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
    const saved = localStorage.getItem("cine-companion-settings");
    if (saved) { const value = JSON.parse(saved) as { baseUrl?: string; token?: string }; return { baseUrl: value.baseUrl ?? "", token: value.token ?? "" }; }
  } catch { /* storage is optional */ }
  return { baseUrl: "", token: "" };
}
const storedSettings = typeof localStorage === "undefined" ? { baseUrl: "", token: "" } : readStoredSettings();
configureClient(storedSettings.baseUrl, storedSettings.token);

interface AppState {
  baseUrl: string; token: string; authenticated: boolean | null;
  page: PageId; personas: Persona[]; activePersonaId: string | null;
  messages: ChatMessage[]; avatarCommand: AvatarCommand; mouthOpen: number;
  connected: boolean; ttsEnabled: boolean; banner: string | null;
  setApiSettings: (baseUrl: string, token: string) => void;
  setAuthenticated: (value: boolean | null) => void;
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
  ...storedSettings, authenticated: null, page: "companion", personas: [], activePersonaId: null, messages: [],
  avatarCommand: { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false },
  mouthOpen: 0, connected: false, ttsEnabled: true, banner: null,
  setApiSettings: (baseUrl, token) => {
    configureClient(baseUrl, token);
    try { localStorage.setItem("cine-companion-settings", JSON.stringify({ baseUrl, token })); } catch { /* private browsing */ }
    set({ baseUrl, token, authenticated: null });
  },
  setAuthenticated: authenticated => set({ authenticated }),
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
