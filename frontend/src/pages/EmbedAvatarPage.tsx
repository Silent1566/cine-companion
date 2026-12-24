import { useEffect, useMemo, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import {
  buildAuthHeaders,
  buildWsUrl,
  type AvatarAsset,
  type AvatarCommand,
  type AvatarEmotion,
  type Persona,
  type WsEnvelope,
} from "../api/client";
import { AvatarStage } from "../avatar/AvatarStage";
import { BUILTIN_PORTRAIT_ORDER } from "../avatar/portraitRegistry";
import { AudioPlayer, type VoiceChunk } from "../voice/AudioPlayer";
import "../avatar/companionStage.css";

export type EmbedBackground = "transparent" | "dark";

export interface EmbedConfig {
  personaId: string;
  baseUrl: string;
  token: string;
  bg: EmbedBackground;
  compact: boolean;
}

export interface EmbedIdentity {
  name: string;
  avatarAssetId: string;
  asset: AvatarAsset | null;
}

export interface EmbedViewState {
  command: AvatarCommand;
  mouthOpen: number;
}

export type EmbedHostAction =
  | { type: "avatar.command"; payload: unknown }
  | { type: "mouth.open"; payload: unknown };

const AVATAR_EMOTIONS: readonly AvatarEmotion[] = [
  "neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy",
];

const EMBED_RESTING_COMMAND: AvatarCommand = {
  emotion: "neutral",
  intensity: 0.45,
  gesture: "none",
  look_at: "user",
  speaking: false,
};

export function isEmbedAvatarPath(pathname: string): boolean {
  return pathname === "/embed/avatar";
}

function normalizeEmbedBaseUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password || parsed.search || parsed.hash) return "";
    return trimmed;
  } catch {
    return "";
  }
}

export function parseEmbedConfig(search: string): EmbedConfig {
  const params = new URLSearchParams(search.startsWith("?") ? search : search ? `?${search}` : "");
  return {
    personaId: params.get("persona_id")?.trim() || "persona-default",
    baseUrl: normalizeEmbedBaseUrl(params.get("base_url") ?? ""),
    token: params.get("token")?.trim() ?? "",
    bg: params.get("bg") === "dark" ? "dark" : "transparent",
    compact: params.get("compact") === "1",
  };
}

export function defaultEmbedIdentity(personaId: string): EmbedIdentity {
  const key = personaId.trim();
  const builtin = BUILTIN_PORTRAIT_ORDER.find(meta => meta.defaultPersonaId === key || meta.assetId === key);
  if (builtin) return { name: builtin.defaultName, avatarAssetId: builtin.assetId, asset: null };
  return { name: key || "影伴", avatarAssetId: "builtin-default-3d", asset: null };
}

export function createEmbedViewState(): EmbedViewState {
  return { command: { ...EMBED_RESTING_COMMAND }, mouthOpen: 0 };
}

function isAvatarEmotion(value: unknown): value is AvatarEmotion {
  return typeof value === "string" && (AVATAR_EMOTIONS as readonly string[]).includes(value);
}

function clampUnit(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function normalizeAvatarCommand(previous: AvatarCommand, raw: unknown): AvatarCommand | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const value = raw as Record<string, unknown>;
  const recognized = isAvatarEmotion(value.emotion)
    || (typeof value.intensity === "number" && Number.isFinite(value.intensity))
    || typeof value.gesture === "string"
    || typeof value.look_at === "string"
    || typeof value.speaking === "boolean";
  if (!recognized) return null;
  return {
    emotion: isAvatarEmotion(value.emotion) ? value.emotion : previous.emotion,
    intensity: typeof value.intensity === "number" && Number.isFinite(value.intensity) ? clampUnit(value.intensity) : previous.intensity,
    gesture: typeof value.gesture === "string" ? value.gesture : previous.gesture,
    look_at: typeof value.look_at === "string" ? value.look_at : previous.look_at,
    speaking: typeof value.speaking === "boolean" ? value.speaking : previous.speaking,
  };
}

function normalizeMouthOpen(raw: unknown): number | null {
  if (typeof raw === "number" && Number.isFinite(raw)) return clampUnit(raw);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const value = raw as Record<string, unknown>;
  for (const key of ["level", "mouth_open", "mouthOpen", "open", "value"]) {
    const candidate = value[key];
    if (typeof candidate === "number" && Number.isFinite(candidate)) return clampUnit(candidate);
  }
  return null;
}

export function parseEmbedHostMessage(raw: unknown): EmbedHostAction | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const data = raw as Record<string, unknown>;
  if (data.source !== "cine-host") return null;
  if (data.type === "avatar.command") return { type: "avatar.command", payload: data.payload };
  if (data.type === "mouth.open") return { type: "mouth.open", payload: data.payload };
  return null;
}

function applyEmbedAction(state: EmbedViewState, action: EmbedHostAction): EmbedViewState {
  if (action.type === "avatar.command") {
    const command = normalizeAvatarCommand(state.command, action.payload);
    return command ? { ...state, command } : state;
  }
  const mouthOpen = normalizeMouthOpen(action.payload);
  return mouthOpen === null ? state : { ...state, mouthOpen };
}

/** Host WebView (Flutter / Android) drives the avatar with postMessage events. */
export function applyEmbedHostMessage(state: EmbedViewState, raw: unknown): EmbedViewState {
  const action = parseEmbedHostMessage(raw);
  return action ? applyEmbedAction(state, action) : state;
}

/** Persona WebSocket frames reuse the same validated command/mouth pipeline. */
export function applyEmbedSocketEnvelope(state: EmbedViewState, envelope: { type?: unknown; payload?: unknown }): EmbedViewState {
  if (!envelope || typeof envelope.type !== "string") return state;
  if (envelope.type === "avatar.command") return applyEmbedAction(state, { type: "avatar.command", payload: envelope.payload });
  if (envelope.type === "mouth.open") return applyEmbedAction(state, { type: "mouth.open", payload: envelope.payload });
  return state;
}

function embedEndpoint(baseUrl: string, path: string): string {
  return `${baseUrl.replace(/\/+$/, "")}${path}`;
}

async function loadEmbedIdentity(config: EmbedConfig, signal: AbortSignal): Promise<EmbedIdentity> {
  const fallback = defaultEmbedIdentity(config.personaId);
  if (!config.personaId) return fallback;
  try {
    const headers = buildAuthHeaders(config.token);
    const personasResponse = await fetch(embedEndpoint(config.baseUrl, "/api/v1/personas"), { headers, signal });
    if (!personasResponse.ok) return fallback;
    const personas = await personasResponse.json() as Persona[];
    const persona = Array.isArray(personas) ? personas.find(item => item.id === config.personaId) : undefined;
    if (!persona) return fallback;
    const assetId = persona.avatar_asset_id?.trim() || fallback.avatarAssetId;
    const identity: EmbedIdentity = {
      name: persona.name?.trim() || fallback.name,
      avatarAssetId: assetId,
      asset: null,
    };
    if (BUILTIN_PORTRAIT_ORDER.some(meta => meta.assetId === assetId)) return identity;
    const avatarsResponse = await fetch(embedEndpoint(config.baseUrl, "/api/v1/avatars"), { headers, signal });
    if (!avatarsResponse.ok) return identity;
    const payload = await avatarsResponse.json() as { avatars?: AvatarAsset[] } | AvatarAsset[];
    const avatars = Array.isArray(payload) ? payload : payload.avatars ?? [];
    return { ...identity, asset: avatars.find(item => item.id === assetId) ?? null };
  } catch {
    return fallback;
  }
}

export interface EmbedAvatarViewProps {
  config: EmbedConfig;
  command: AvatarCommand;
  mouthOpen: number;
  connected?: boolean;
  identity?: EmbedIdentity;
}

export function EmbedAvatarView({ config, command, mouthOpen, connected = false, identity }: EmbedAvatarViewProps) {
  const resolvedIdentity = identity ?? defaultEmbedIdentity(config.personaId);
  const isThinking = command.emotion === "thinking";
  return (
    <main className={`embed-avatar-page bg-${config.bg}${config.compact ? " is-compact" : ""}`} data-bg={config.bg} aria-label="影伴嵌入舞台">
      {!config.compact && (
        <header className="embed-avatar-header">
          <span className="embed-avatar-title"><Sparkles size={14} aria-hidden="true" /><strong>{resolvedIdentity.name}</strong></span>
          <span className={connected ? "embed-avatar-status is-online" : "embed-avatar-status"} role="status">
            <i aria-hidden="true" />{connected ? "已连接" : "等待连接"}
          </span>
        </header>
      )}
      <div className={isThinking ? "embed-avatar-stage stage-thinking-frame is-thinking" : "embed-avatar-stage stage-thinking-frame"}>
        <AvatarStage
          asset={resolvedIdentity.asset}
          fallbackAssetId={resolvedIdentity.avatarAssetId}
          baseUrl={config.baseUrl}
          token={config.token}
          command={command}
          mouthOpen={mouthOpen}
        />
        {isThinking && (
          <span className="stage-thinking-badge" role="status" aria-label="影伴正在思考">
            <Sparkles className="stage-thinking-spark" size={12} aria-hidden="true" />正在思考
          </span>
        )}
      </div>
    </main>
  );
}

/** Standalone /embed/avatar page. URL tokens stay in memory and are never persisted. */
export function EmbedAvatarPage() {
  const config = useMemo(() => parseEmbedConfig(typeof window !== "undefined" ? window.location.search : ""), []);
  const [identity, setIdentity] = useState<EmbedIdentity>(() => defaultEmbedIdentity(config.personaId));
  const [view, setView] = useState<EmbedViewState>(createEmbedViewState);
  const [connected, setConnected] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const audioRef = useRef<AudioPlayer | null>(null);

  useEffect(() => {
    if (typeof document === "undefined") return;
    document.documentElement.dataset.cineEmbedBg = config.bg;
    return () => { delete document.documentElement.dataset.cineEmbedBg; };
  }, [config.bg]);

  useEffect(() => {
    const player = new AudioPlayer(level => setView(previous => ({ ...previous, mouthOpen: level })));
    audioRef.current = player;
    return () => { player.dispose(); audioRef.current = null; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadEmbedIdentity(config, controller.signal).then(next => {
      if (!controller.signal.aborted) setIdentity(next);
    }).catch(() => undefined);
    return () => controller.abort();
  }, [config]);

  useEffect(() => {
    const onMessage = (event: MessageEvent): void => {
      setView(previous => applyEmbedHostMessage(previous, event.data));
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  useEffect(() => {
    if (!config.personaId) return;
    let socket: WebSocket;
    try {
      socket = new WebSocket(buildWsUrl(config.baseUrl, config.personaId, config.token));
    } catch {
      setConnected(false);
      return;
    }
    socketRef.current = socket;
    const isCurrent = (): boolean => socketRef.current === socket;
    socket.onopen = () => { if (isCurrent()) setConnected(true); };
    socket.onclose = () => { if (isCurrent()) setConnected(false); };
    socket.onerror = () => { if (isCurrent()) setConnected(false); };
    socket.onmessage = event => {
      if (!isCurrent()) return;
      try {
        const envelope = JSON.parse(String(event.data)) as WsEnvelope<Record<string, unknown>>;
        if (envelope.type === "avatar.command" || envelope.type === "mouth.open") {
          setView(previous => applyEmbedSocketEnvelope(previous, envelope));
        } else if (envelope.type === "voice.chunk") {
          const chunk = envelope.payload as unknown as Partial<VoiceChunk>;
          if (chunk && typeof chunk.audio_base64 === "string" && chunk.audio_base64) {
            audioRef.current?.enqueue({
              audio_base64: chunk.audio_base64,
              ...(typeof chunk.format === "string" ? { format: chunk.format } : {}),
              ...(typeof chunk.seq === "number" ? { seq: chunk.seq } : {}),
              ...(typeof chunk.text === "string" ? { text: chunk.text } : {}),
            });
          }
        }
      } catch { /* ignore malformed frames; host messages remain independent */ }
    };
    return () => {
      socket.onopen = null;
      socket.onclose = null;
      socket.onerror = null;
      socket.onmessage = null;
      socket.close();
      if (socketRef.current === socket) socketRef.current = null;
      setConnected(false);
    };
  }, [config.personaId, config.baseUrl, config.token]);

  return (
    <EmbedAvatarView
      config={config}
      command={view.command}
      mouthOpen={view.mouthOpen}
      connected={connected}
      identity={identity}
    />
  );
}
