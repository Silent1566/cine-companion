import { useEffect, useState, useSyncExternalStore, type CSSProperties } from "react";
import { Captions, Check, ChevronLeft, Clapperboard, Eye, Film, Heart, LockKeyhole, MessageCircle, MonitorUp, Pause, Play, Radio, RotateCcw, Send, Users, X } from "lucide-react";
import { api, createWsEnvelope, type AvatarCommand, type AvatarEmotion, type Persona } from "../api/client";
import type { ChatTurnStage, DanmakuItem, ProactiveMode, SubtitleCue, WatchControlSuggestion, WatchDiaryResult, WatchParticipant, WatchSession, WatchSessionCreatePayload, WatchSessionEndResponse } from "../api/watchTypes";
import { BuiltinPortraitStage } from "../avatar/BuiltinPortraitStage";
import { useAppStore } from "../stores/appStore";
import { captureVideoKeyframe } from "../watch/frameDiff";
import { detectSubtitleFormat, getActiveSubtitleText, getSpoilerSafeWindow, parseSubtitles, type SubtitleFormat } from "../watch/subtitles";
import "./WatchRoomPage.css";

const MODES: Array<{ value: ProactiveMode; label: string; description: string }> = [
  { value: "quiet", label: "安静", description: "静静陪你看，提问时再回应" },
  { value: "balanced", label: "自然", description: "在恰当的时候聊上几句" },
  { value: "chatty", label: "热闹", description: "多一点互动与即兴吐槽" },
];
const EMOTIONS: AvatarEmotion[] = ["neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy"];
const EMOTION_LABELS: Record<AvatarEmotion, string> = { neutral: "陪你看", happy: "很开心", amused: "会心一笑", surprised: "有些惊讶", thinking: "在想了", touched: "被打动了", annoyed: "有点在意", sleepy: "放松陪你" };

const VISION_HINTS = {
  ready: "已返回画面描述。硬字幕可能漏读，准确对白建议导入字幕文件。",
  unavailable: "未配置视觉模型，请在配置中心选择支持图片的模型后重试。",
  timeout: "画面识别超时，请稍后重试。",
  failed: "画面识别失败，请检查模型是否支持图片及服务连接。",
  empty: "未返回画面描述，请暂停在清晰画面后再试。",
  duplicate: "画面相同，未重复识别。需要时可点「看一眼当前画面」。",
};
type VisionStatus = keyof typeof VISION_HINTS;

interface CompanionActivity { stage?: ChatTurnStage; emotion: AvatarEmotion; speaking: boolean }
interface RoomChatMessage { id: string; role: "user" | "assistant"; personaId?: string; name: string; text: string; playbackMs: number; streaming?: boolean }
interface RoomDanmaku extends DanmakuItem { lane: number }
export interface WatchRoomState {
  mode: "local" | "capture";
  title: string;
  season: string;
  episode: string;
  captureProgress: string;
  personas: Persona[];
  selectedPersonaIds: string[];
  loadingPersonas: boolean;
  videoUrl: string | null;
  videoName: string;
  subtitleName: string;
  subtitlesText: string;
  subtitlesFormat?: SubtitleFormat;
  cues: SubtitleCue[];
  phase: "setup" | "watching" | "ended";
  session: WatchSession | null;
  busy: boolean;
  error: string | null;
  notice: string | null;
  connection: "offline" | "connecting" | "online";
  proactiveMode: ProactiveMode;
  positionMs: number;
  durationMs: number;
  durationWatchedMs: number;
  isPlaying: boolean;
  captureActive: boolean;
  captureStarting: boolean;
  captureStats: { uploaded: number; skipped: number; lastDiff: number | null };
  vision: { positionMs: number; status: "waiting" | "unconfirmed" | VisionStatus; durationMs?: number; source?: "imported" | "hard" | "none"; hasDescription?: boolean } | null;
  danmakuEnabled: boolean;
  danmaku: RoomDanmaku[];
  messages: RoomChatMessage[];
  activity: Record<string, CompanionActivity>;
  suggestion: WatchControlSuggestion | null;
  chatOpen: boolean;
  draftChat: string;
  targetPersonaId: string;
  userRating: string;
  notes: string;
  result: WatchSessionEndResponse | null;
  diaryDrafts: Record<string, WatchDiaryResult>;
  savingDiaryId: string | null;
  savedDiaryIds: string[];
}

interface WatchRoomOptions { personas?: Persona[]; activePersonaId?: string | null; baseUrl?: string; token?: string; useTools?: boolean }
type SetupChanges = Partial<Pick<WatchRoomState, "mode" | "title" | "season" | "episode" | "captureProgress" | "draftChat" | "targetPersonaId" | "userRating" | "notes" | "chatOpen" | "danmakuEnabled">>;

function initialState(options: WatchRoomOptions): WatchRoomState {
  const personas = options.personas ?? [];
  const selected = personas.find(item => item.id === options.activePersonaId)?.id ?? personas[0]?.id;
  return {
    mode: "local", title: "", season: "", episode: "", captureProgress: "0:00", personas, selectedPersonaIds: selected ? [selected] : [], loadingPersonas: false,
    videoUrl: null, videoName: "", subtitleName: "", subtitlesText: "", cues: [], phase: "setup", session: null, busy: false, error: null, notice: null,
    connection: "offline", proactiveMode: "balanced", positionMs: 0, durationMs: 0, durationWatchedMs: 0, isPlaying: false, captureActive: false, captureStarting: false,
    captureStats: { uploaded: 0, skipped: 0, lastDiff: null }, vision: null, danmakuEnabled: true, danmaku: [], messages: [], activity: {}, suggestion: null,
    chatOpen: true, draftChat: "", targetPersonaId: "", userRating: "", notes: "", result: null, diaryDrafts: {}, savingDiaryId: null, savedDiaryIds: [],
  };
}

export function watchRoomWsUrl(baseUrl: string, sessionId: string, token: string): string {
  const base = baseUrl.trim().replace(/\/+$/, "") || (typeof window !== "undefined" ? `${window.location.protocol}//${window.location.host}` : "http://127.0.0.1:8765");
  const url = `${base.replace(/^https:/i, "wss:").replace(/^http:/i, "ws:")}/ws/v1/watch/room/${encodeURIComponent(sessionId)}`;
  return token.trim() ? `${url}?token=${encodeURIComponent(token.trim())}` : url;
}

function emotion(value: unknown): AvatarEmotion { return EMOTIONS.includes(value as AvatarEmotion) ? value as AvatarEmotion : "neutral"; }
function record(value: unknown): Record<string, unknown> | null { return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null; }
function positiveEpisode(value: string): number | null {
  if (!value.trim()) return null;
  const number = Number(value);
  if (!Number.isSafeInteger(number) || number < 1) throw new Error("季数与集数请填写大于零的整数。");
  return number;
}
function progressMs(value: string): number {
  const match = value.trim().match(/^(?:(\d+):)?(\d+):(\d{2})$/);
  if (!match || Number(match[3]) > 59 || (match[1] !== undefined && Number(match[2]) > 59)) throw new Error("影片进度请填写分:秒，例如 10:00。");
  const ms = ((Number(match[1] ?? 0) * 60 + Number(match[2])) * 60 + Number(match[3])) * 1000;
  if (!Number.isSafeInteger(ms)) throw new Error("影片进度过大，请重新填写。");
  return ms;
}

/** Owns browser resources and the room event model, independent of React rendering. */
export class WatchRoomController {
  private state: WatchRoomState;
  private options: WatchRoomOptions;
  private listeners = new Set<() => void>();
  private socket: WebSocket | null = null;
  private video: HTMLVideoElement | null = null;
  private stream: MediaStream | null = null;
  private timer: ReturnType<typeof setInterval> | null = null;
  private disposed = false;
  private previousGrid: Uint8Array | null = null;
  private lastUploadAt = -Infinity;
  private lastSampleAt = 0;
  private lastStateAt = 0;
  private lastTickAt = 0;
  private captureBase = 0;
  private captureAnchor = 0;
  private timelineRevision = 0;
  private pendingDanmaku: DanmakuItem[] = [];
  private nextLane = 0;
  private subtitleRead = 0;
  private captureRead = 0;
  private modeWrites: Promise<unknown> = Promise.resolve();
  private modeRevision = 0;

  constructor(options: WatchRoomOptions = {}) { this.options = options; this.state = initialState(options); }
  getSnapshot = (): WatchRoomState => this.state;
  subscribe = (listener: () => void): (() => void) => { this.listeners.add(listener); return () => this.listeners.delete(listener); };
  private update(changes: Partial<WatchRoomState>): void { this.state = { ...this.state, ...changes }; for (const listener of this.listeners) listener(); }
  activate(): void { this.disposed = false; }
  clearError(): void { this.update({ error: null, notice: null }); }
  reportVideoError(): void { this.update({ error: "浏览器没有播放成功。请尝试 MP4 / WebM 格式，或改用窗口/屏幕陪看。" }); }

  setConfiguration(baseUrl: string, token: string, useTools = true): void {
    const changed = baseUrl !== this.options.baseUrl || token !== this.options.token;
    this.options = { ...this.options, baseUrl, token, useTools };
    if (changed && this.state.phase === "watching") this.connectSocket();
  }
  setPersonas(personas: Persona[]): void {
    const selection = this.state.selectedPersonaIds.filter(id => personas.some(persona => persona.id === id));
    const fallback = personas.find(persona => persona.id === this.options.activePersonaId)?.id ?? personas[0]?.id;
    this.update({ personas, selectedPersonaIds: selection.length ? selection : fallback ? [fallback] : [] });
  }
  async loadPersonas(): Promise<void> {
    if (this.state.loadingPersonas || this.state.personas.length) return;
    this.update({ loadingPersonas: true });
    try { const personas = await api.get<Persona[]>("/api/v1/personas"); if (!this.disposed) { this.setPersonas(personas); this.update({ loadingPersonas: false }); } }
    catch { if (!this.disposed) this.update({ loadingPersonas: false, error: "暂时没有连上影伴服务。请检查配置中心的服务地址，再重试。" }); }
  }
  updateSetup(changes: SetupChanges): void {
    if (this.state.busy && this.state.phase === "setup") return;
    if (changes.mode && this.state.phase !== "setup") return;
    if (changes.mode === "local" && this.state.mode === "capture") this.stopCapture();
    this.update(changes);
  }
  togglePersona(id: string): void {
    if (this.state.phase !== "setup" || this.state.busy || !this.state.personas.some(persona => persona.id === id)) return;
    const selected = this.state.selectedPersonaIds;
    this.update({ selectedPersonaIds: selected.includes(id) ? selected.filter(item => item !== id) : [...selected, id] });
  }
  setVideoFile(file: File): void {
    if (this.state.phase !== "setup" || this.state.busy) return;
    if (file.type && !file.type.startsWith("video/")) { this.update({ error: "请选择视频文件，或换一个浏览器支持的格式。" }); return; }
    try {
      const url = URL.createObjectURL(file);
      if (this.state.videoUrl) URL.revokeObjectURL(this.state.videoUrl);
      this.update({ videoUrl: url, videoName: file.name, title: this.state.title || file.name.replace(/\.[^.]+$/, ""), error: null });
    } catch { this.update({ error: "没有读到这部视频，请重新选择文件。" }); }
  }
  async setSubtitleFile(file: File | null): Promise<void> {
    if (this.state.phase !== "setup" || this.state.busy) return;
    const request = ++this.subtitleRead;
    if (!file) { this.update({ subtitleName: "", subtitlesText: "", subtitlesFormat: undefined, cues: [] }); return; }
    try {
      const content = await file.text();
      if (request !== this.subtitleRead || this.disposed) return;
      const format = detectSubtitleFormat(file.name, content);
      const cues = parseSubtitles(content, format);
      this.update({ subtitleName: file.name, subtitlesText: cues.length ? content : "", subtitlesFormat: cues.length ? format : undefined, cues, error: cues.length ? null : "没有找到可用字幕。请检查字幕文件的格式与时间轴，或先不加载字幕。" });
    } catch { if (request === this.subtitleRead && !this.disposed) this.update({ error: "字幕没有读取成功，请重新选择字幕文件。" }); }
  }

  private onCaptureEnded = (): void => {
    this.stopCapture();
    this.update({ notice: "屏幕共享已停止。可以重新选择窗口，或结束本次陪看。" });
  };
  private releaseStream(): void {
    if (this.stream) {
      for (const track of this.stream.getVideoTracks()) track.removeEventListener("ended", this.onCaptureEnded);
      for (const track of this.stream.getTracks()) track.stop();
      this.stream = null;
    }
    if (this.video?.srcObject) this.video.srcObject = null;
  }
  async startCapture(): Promise<void> {
    if (this.state.mode !== "capture" || this.state.captureStarting || this.state.busy) return;
    if (typeof navigator === "undefined" || typeof navigator.mediaDevices?.getDisplayMedia !== "function") {
      this.update({ error: "当前浏览器不支持屏幕共享。请使用桌面版 Chrome 或 Edge，并通过安全地址访问；也可以改用本地放映室。" }); return;
    }
    const request = ++this.captureRead;
    this.update({ captureStarting: true, error: null });
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
      if (this.disposed || request !== this.captureRead) { for (const track of stream.getTracks()) track.stop(); return; }
      this.releaseStream();
      this.stream = stream;
      for (const track of stream.getVideoTracks()) track.addEventListener("ended", this.onCaptureEnded);
      this.previousGrid = null;
      this.lastUploadAt = -Infinity;
      this.update({ captureActive: true, vision: null, error: null });
      this.attachVideo(this.video);
      if (this.state.phase === "watching") this.resetCaptureTimeline(this.capturePosition());
    } catch {
      if (!this.disposed && request === this.captureRead) this.update({ error: "没有开始共享画面。请重新选择窗口并允许共享，或改用本地放映室。" });
    } finally {
      if (!this.disposed && request === this.captureRead) this.update({ captureStarting: false });
    }
  }
  stopCapture(): void {
    ++this.captureRead;
    const position = this.capturePosition();
    this.releaseStream();
    this.update({ captureActive: false, captureStarting: false, isPlaying: false, vision: null });
    if (this.state.phase === "watching" && this.state.mode === "capture") this.resetCaptureTimeline(position);
  }
  attachVideo = (video: HTMLVideoElement | null): void => {
    this.video = video;
    if (video && this.stream && this.state.mode === "capture") {
      video.srcObject = this.stream;
      video.muted = true;
      void video.play().catch(() => { if (!this.disposed) this.update({ notice: "共享画面已就绪，请点一下预览画面开始显示。" }); });
    }
  }

  async startSession(): Promise<void> {
    if (this.state.busy || this.state.phase !== "setup") return;
    if (!this.state.selectedPersonaIds.length) { this.update({ error: "至少邀请一位影伴，再开始陪看。" }); return; }
    if (this.state.mode === "local" && !this.state.videoUrl) { this.update({ error: "请先选择一部本地视频。" }); return; }
    if (this.state.mode === "capture" && !this.stream) { await this.startCapture(); if (!this.stream) return; }
    let payload: WatchSessionCreatePayload;
    let position = 0;
    try {
      const season = positiveEpisode(this.state.season);
      const episode = positiveEpisode(this.state.episode);
      const title = this.state.title.trim() || (this.state.mode === "capture" ? "窗口陪看" : this.state.videoName.replace(/\.[^.]+$/, ""));
      if (this.state.mode === "capture") position = progressMs(this.state.captureProgress);
      payload = {
        persona_id: this.state.selectedPersonaIds[0], persona_ids: [...this.state.selectedPersonaIds], client_type: this.state.mode === "local" ? "web_local" : "web_capture",
        media_ref: { media_key: `local:${title}${season !== null || episode !== null ? `:s${season ?? 1}:e${episode ?? 1}` : ""}`, media_type: season !== null || episode !== null ? "tv" : "movie", title, season, episode },
        proactive_mode: this.state.proactiveMode,
        ...(this.state.subtitlesText && this.state.subtitlesFormat ? { subtitles_text: this.state.subtitlesText, subtitles_format: this.state.subtitlesFormat } : {}),
      };
    } catch (error) { this.update({ error: error instanceof Error ? error.message : "请检查影片信息与进度。" }); return; }
    this.update({ busy: true, error: null });
    try {
      const session = await api.post<WatchSession>("/api/v1/watch/sessions", payload);
      if (this.disposed) return;
      this.timelineRevision = 0;
      this.captureBase = position;
      this.captureAnchor = performance.now();
      this.lastTickAt = Date.now();
      this.update({ session, phase: "watching", busy: false, positionMs: position, proactiveMode: session.proactive_mode, isPlaying: this.state.mode === "capture" && this.state.captureActive });
      this.connectSocket();
      this.timer = setInterval(() => {
        this.syncPlayback();
        if (this.state.mode === "capture" && this.state.captureActive && this.state.isPlaying && Date.now() - this.lastSampleAt >= 1000) this.captureFrame();
      }, 250);
    } catch { if (!this.disposed) this.update({ busy: false, error: "陪看房间没有创建成功。请检查影伴服务，再点一次开始陪看。" }); }
  }

  private closeSocket(): void {
    if (!this.socket) return;
    const socket = this.socket;
    this.socket = null;
    socket.onopen = socket.onclose = socket.onerror = socket.onmessage = null;
    socket.close();
  }
  connectSocket(): void {
    if (!this.state.session || this.state.phase !== "watching" || this.disposed) return;
    this.closeSocket();
    this.update({ connection: "connecting", vision: null, error: null });
    try {
      const socket = new WebSocket(watchRoomWsUrl(this.options.baseUrl ?? "", this.state.session.id, this.options.token ?? ""));
      this.socket = socket;
      socket.onopen = () => {
        if (this.socket !== socket || this.disposed) return;
        this.update({ connection: "online" });
        this.syncPlayback(true);
        this.send("watch.proactive_mode", { watch_session_id: this.state.session!.id, mode: this.state.proactiveMode });
      };
      socket.onmessage = event => { if (this.socket === socket && !this.disposed) this.receive(event.data); };
      socket.onclose = () => { if (this.socket === socket && !this.disposed) this.update({ connection: "offline", notice: "房间连接已断开。影片可以继续播放，点重新连接后继续聊天。" }); };
      socket.onerror = () => { if (this.socket === socket && !this.disposed) this.update({ connection: "offline", error: "房间连接暂不可用。请检查服务地址与访问令牌，再重新连接。" }); };
    } catch { this.update({ connection: "offline", error: "暂时无法打开陪看连接。请检查浏览器与服务地址，再重新连接。" }); }
  }
  private send(type: string, payload: Record<string, unknown>): boolean {
    if (!this.socket || this.socket.readyState !== 1 || this.disposed) return false;
    try { this.socket.send(JSON.stringify(createWsEnvelope(type, payload))); return true; }
    catch { this.update({ connection: "offline", error: "消息没有发出，房间连接可能已断开。请重新连接后再试。" }); return false; }
  }

  syncPlayback(force = false): void {
    if (this.state.phase !== "watching" || !this.state.session || this.disposed) return;
    const now = Date.now();
    // Older servers do not send watch.vision. A missing reply is not a model timeout.
    if (this.state.vision?.status === "waiting" && now - this.lastUploadAt >= 20_000) {
      this.update({ vision: { ...this.state.vision, status: "unconfirmed" } });
    }
    let positionMs = this.state.positionMs;
    let durationMs = this.state.durationMs;
    let isPlaying = this.state.isPlaying;
    if (this.state.mode === "capture") {
      positionMs = this.capturePosition();
    } else if (this.video) {
      positionMs = Number.isFinite(this.video.currentTime) ? Math.max(0, Math.round(this.video.currentTime * 1000)) : positionMs;
      durationMs = Number.isFinite(this.video.duration) ? Math.max(0, Math.round(this.video.duration * 1000)) : 0;
      isPlaying = !this.video.paused && !this.video.ended;
    }
    const elapsed = this.lastTickAt ? Math.max(0, Math.min(1000, now - this.lastTickAt)) : 0;
    const watched = this.state.durationWatchedMs + (this.state.isPlaying ? elapsed : 0);
    this.lastTickAt = now;
    const visible = this.state.danmaku.filter(item => now - item.createdAt < 8000 && item.playback_ms <= positionMs);
    if (positionMs !== this.state.positionMs || durationMs !== this.state.durationMs || isPlaying !== this.state.isPlaying || watched !== this.state.durationWatchedMs || visible.length !== this.state.danmaku.length) {
      this.update({ positionMs, durationMs, isPlaying, durationWatchedMs: watched, danmaku: visible });
    }
    const ready = this.pendingDanmaku.filter(item => item.playback_ms <= positionMs && now - item.createdAt < 15000);
    this.pendingDanmaku = this.pendingDanmaku.filter(item => item.playback_ms > positionMs && now - item.createdAt < 15000);
    for (const item of ready) this.addDanmaku(item);
    if (force || now - this.lastStateAt >= 1000) {
      this.lastStateAt = now;
      const timeline = this.state.mode === "capture" ? { timeline_revision: this.timelineRevision } : {};
      this.send("watch.state", { ...timeline, watch_session_id: this.state.session.id, media_ref: this.state.session.media_ref, position_ms: positionMs, duration_ms: durationMs, is_playing: isPlaying });
      this.send("watch.subtitle_window", { ...timeline, watch_session_id: this.state.session.id, position_ms: positionMs, cues: getSpoilerSafeWindow(this.state.cues, positionMs) });
    }
  }
  private capturePosition(): number {
    const elapsed = this.state.isPlaying ? Math.max(0, Math.floor(performance.now() - this.captureAnchor)) : 0;
    return Math.min(Number.MAX_SAFE_INTEGER, this.captureBase + elapsed);
  }
  private resetCaptureTimeline(positionMs: number): void {
    this.timelineRevision++;
    this.captureBase = positionMs;
    this.captureAnchor = performance.now();
    this.previousGrid = null;
    this.pendingDanmaku = [];
    this.update({ positionMs, captureProgress: formatPosition(positionMs), error: null, vision: null, suggestion: null, danmaku: [] });
    this.syncPlayback(true);
  }
  alignCaptureProgress(): void {
    if (this.state.mode !== "capture" || this.state.phase !== "watching" || this.state.busy) return;
    try { this.resetCaptureTimeline(progressMs(this.state.captureProgress)); }
    catch (error) { this.update({ error: error instanceof Error ? error.message : "请检查影片进度。" }); }
  }
  seekCapture(deltaMs: number): void {
    if (this.state.mode !== "capture" || this.state.phase !== "watching" || this.state.busy || !Number.isSafeInteger(deltaMs)) return;
    const next = this.capturePosition() + deltaMs;
    this.resetCaptureTimeline(Math.max(0, Math.min(Number.MAX_SAFE_INTEGER, next)));
  }
  setCapturePlaying(playing: boolean): void {
    if (this.state.mode !== "capture" || this.state.phase !== "watching") return;
    this.syncPlayback();
    this.captureBase = this.state.positionMs;
    this.captureAnchor = performance.now();
    this.update({ isPlaying: playing && this.state.captureActive });
    this.syncPlayback(true);
  }
  captureFrame(reason: "change" | "user_ask" = "change"): void {
    if (this.state.vision?.status === "waiting" || (reason === "change" && this.state.vision?.status === "unavailable")) return;
    if (this.state.phase !== "watching" || !this.video || (this.state.mode === "capture" && !this.state.captureActive) || this.state.connection !== "online") {
      if (reason === "user_ask") this.update({ error: "请先加载画面并连接房间，再让影伴看一眼。" }); return;
    }
    if (this.video.readyState < 2 || !this.video.videoWidth) {
      if (reason === "user_ask") this.update({ error: "画面还没有加载完成，请稍等再试。" }); return;
    }
    const now = Date.now();
    this.lastSampleAt = now;
    try {
      const frame = captureVideoKeyframe(this.video, this.previousGrid, { reason, threshold: 0.12, minIntervalMs: 3000, elapsedMs: now - this.lastUploadAt });
      if (!frame) { this.update({ captureStats: { ...this.state.captureStats, skipped: this.state.captureStats.skipped + 1 } }); return; }
      this.syncPlayback(true);
      if (!this.send("watch.keyframe", { ...(this.state.mode === "capture" ? { timeline_revision: this.timelineRevision } : {}), watch_session_id: this.state.session!.id, position_ms: this.state.positionMs, image_base64: frame.imageBase64, frame_hash: frame.frameHash, diff_score: frame.diffScore, reason })) return;
      this.previousGrid = frame.grid;
      this.lastUploadAt = now;
      this.update({
        captureStats: { ...this.state.captureStats, uploaded: this.state.captureStats.uploaded + 1, lastDiff: frame.diffScore },
        vision: { positionMs: this.state.positionMs, status: "waiting" },
      });
    } catch { this.update({ error: "没有采到当前画面。请重新选择共享窗口，或检查视频是否正常播放。" }); }
  }

  async setProactiveMode(mode: ProactiveMode): Promise<void> {
    if (this.state.busy && this.state.phase === "setup") return;
    this.update({ proactiveMode: mode });
    if (!this.state.session || this.state.phase !== "watching") return;
    const sessionId = this.state.session.id;
    const revision = ++this.modeRevision;
    this.send("watch.proactive_mode", { watch_session_id: sessionId, mode });
    this.modeWrites = this.modeWrites.catch(() => undefined).then(() => api.patch(`/api/v1/watch/sessions/${encodeURIComponent(sessionId)}`, { proactive_mode: mode }));
    try { await this.modeWrites; }
    catch { if (revision === this.modeRevision && !this.disposed) this.update({ error: "陪看档位已经切换，但暂时没有保存成功。请恢复连接后，再点一次这个档位。" }); }
  }
  private nameFor(id?: string): string {
    return this.state.session?.participants.find(item => item.persona_id === id)?.name ?? this.state.personas.find(item => item.id === id)?.name ?? "影伴";
  }
  private setActivity(id: string, changes: Partial<CompanionActivity>): void {
    const current = this.state.activity[id] ?? { emotion: "neutral", speaking: false };
    this.update({ activity: { ...this.state.activity, [id]: { ...current, ...changes } } });
  }
  private addDanmaku(item: DanmakuItem): void {
    if (this.state.messages.some(message => message.id === item.id)) return;
    const lane = this.nextLane++ % 5;
    this.update({
      danmaku: [...this.state.danmaku.filter(previous => previous.lane !== lane), { ...item, lane }],
      messages: [...this.state.messages, { id: item.id, role: "assistant" as const, personaId: item.persona_id, name: item.persona_name ?? this.nameFor(item.persona_id), text: item.text, playbackMs: item.playback_ms }].slice(-120),
    });
    if (item.persona_id) this.setActivity(item.persona_id, { emotion: emotion(item.emotion) });
  }
  receive(data: unknown): void {
    let envelope: Record<string, unknown> | null;
    try { envelope = record(typeof data === "string" ? JSON.parse(data) : data); } catch { return; }
    const payload = record(envelope?.payload);
    if (!envelope || !payload || !this.state.session || this.state.phase !== "watching") return;
    if (typeof payload.watch_session_id === "string" && payload.watch_session_id !== this.state.session.id) return;
    if (payload.timeline_revision !== undefined && payload.timeline_revision !== this.timelineRevision) return;
    if (envelope.type === "watch.vision") {
      // After a jump, the same millisecond can belong to two different frames.
      if (this.timelineRevision > 0 && payload.timeline_revision === undefined) return;
      const pending = this.state.vision;
      const { status, duration_ms: durationMs } = payload;
      // Match the in-flight frame, not the highest timestamp: playback can rewind.
      if (payload.watch_session_id !== this.state.session.id || pending?.status !== "waiting" || payload.position_ms !== pending.positionMs
        || typeof status !== "string" || !Object.hasOwn(VISION_HINTS, status)
        || typeof durationMs !== "number" || !Number.isSafeInteger(durationMs) || durationMs < 0) return;
      const source = payload.subtitle_source;
      this.update({ vision: { positionMs: pending.positionMs, status: status as VisionStatus, durationMs,
        source: source === "hard" || source === "imported" || source === "none" ? source : undefined,
        hasDescription: payload.has_description === true,
      } });
      return;
    }
    const personaId = typeof payload.persona_id === "string" ? payload.persona_id : this.state.session.persona_id;
    const name = typeof payload.persona_name === "string" ? payload.persona_name : this.nameFor(personaId);
    if (envelope.type === "danmaku.push" && typeof payload.text === "string" && payload.text.trim()) {
      const playback = typeof payload.playback_ms === "number" && Number.isFinite(payload.playback_ms) ? Math.max(0, payload.playback_ms) : this.state.positionMs;
      const item: DanmakuItem = { id: `${typeof payload.id === "string" ? payload.id : envelope.id ?? Date.now()}-${personaId}`, watch_session_id: this.state.session.id, persona_id: personaId, persona_name: name, text: payload.text, emotion: emotion(payload.emotion), playback_ms: playback, style: typeof payload.style === "string" ? payload.style : "scroll", createdAt: Date.now() };
      if (playback > this.state.positionMs) this.pendingDanmaku = [...this.pendingDanmaku, item].slice(-32);
      else this.addDanmaku(item);
    } else if (envelope.type === "watch.control_suggestion" && (payload.action === "pause" || payload.action === "seek_relative") && typeof payload.reason === "string") {
      this.update({ suggestion: { watch_session_id: this.state.session.id, persona_id: personaId, persona_name: name, action: payload.action, reason: payload.reason, delta_ms: typeof payload.delta_ms === "number" && Number.isFinite(payload.delta_ms) ? payload.delta_ms : -8000 } });
    } else if (envelope.type === "chat.status" && ["thinking", "tooling", "streaming"].includes(String(payload.stage))) {
      this.setActivity(personaId, { stage: payload.stage as ChatTurnStage });
    } else if ((envelope.type === "chat.delta" || envelope.type === "chat.done") && typeof payload.turn_id === "string") {
      const id = `${payload.turn_id}:${personaId}`;
      const old = this.state.messages.find(message => message.id === id);
      const done = envelope.type === "chat.done";
      const text = done ? payload.full_text : payload.delta;
      if (typeof text !== "string") return;
      const message: RoomChatMessage = { id, role: "assistant", personaId, name, text: done ? text : (old?.text ?? "") + text, playbackMs: old?.playbackMs ?? this.state.positionMs, streaming: !done };
      this.update({ messages: (old ? this.state.messages.map(item => item.id === id ? message : item) : [...this.state.messages, message]).slice(-120) });
      this.setActivity(personaId, { stage: done ? undefined : "streaming", ...(done ? { emotion: emotion(payload.emotion), speaking: false } : {}) });
    } else if (envelope.type === "avatar.command") {
      this.setActivity(personaId, { emotion: emotion(payload.emotion), speaking: payload.speaking === true });
    } else if (envelope.type === "error") {
      this.update({ error: typeof payload.message === "string" ? payload.message : "影伴暂时没能回应，请稍后再试。", activity: {} });
    } else if (envelope.type === "memory.updated") {
      this.update({ notice: "新的共同回忆已保存，结束陪看后可以在手账里重温。" });
    }
  }
  sendChat(): void {
    const text = this.state.draftChat.trim();
    if (!text || !this.state.session || this.state.phase !== "watching") return;
    if (this.state.connection !== "online") { this.update({ error: "房间连接已断开。草稿还在，重新连接后再发送。" }); return; }
    const target = this.state.targetPersonaId;
    if (target && !this.state.session.participants.some(item => item.persona_id === target)) { this.update({ error: "这位影伴不在当前房间，请重新选择聊天对象。" }); return; }
    this.syncPlayback(true);
    if (!this.send("chat.send", { text, watch_session_id: this.state.session.id, ...(target ? { target_persona_id: target } : {}), request_tts: false, use_tools: this.options.useTools ?? true, episode_progress: { title: this.state.session.media_ref.title, season: this.state.session.media_ref.season ?? null, episode: this.state.session.media_ref.episode ?? null, position_ms: this.state.positionMs } })) return;
    const id = `user-${Date.now()}-${Math.random().toString(16).slice(2)}`;
    this.update({ draftChat: "", error: null, messages: [...this.state.messages, { id, role: "user" as const, name: "你", text, playbackMs: this.state.positionMs }].slice(-120) });
    for (const participant of this.state.session.participants) if (!target || participant.persona_id === target) this.setActivity(participant.persona_id, { stage: "thinking" });
  }
  dismissSuggestion(): void { this.update({ suggestion: null }); }
  applyControlSuggestion(): void {
    const suggestion = this.state.suggestion;
    if (!suggestion) return;
    if (this.state.mode === "capture") { this.update({ notice: "请在原播放窗口完成暂停或回退，再对齐这里的影片进度。", suggestion: null }); return; }
    if (!this.video) return;
    if (suggestion.action === "pause") this.video.pause();
    else {
      const duration = Number.isFinite(this.video.duration) ? this.video.duration : Infinity;
      this.video.currentTime = Math.max(0, Math.min(duration, this.video.currentTime + (suggestion.delta_ms ?? -8000) / 1000));
    }
    this.update({ suggestion: null });
    this.syncPlayback(true);
  }

  async handleVideoEnded(): Promise<void> {
    if (this.state.mode === "local") await this.endSession();
  }

  async endSession(): Promise<void> {
    if (!this.state.session || this.state.phase !== "watching" || this.state.busy) return;
    const rating = this.state.userRating.trim() ? Number(this.state.userRating) : null;
    if (rating !== null && (!Number.isFinite(rating) || rating < 0 || rating > 10)) { this.update({ error: "评分请填写 0–10 之间的数字，也可以留空。" }); return; }
    this.syncPlayback(true);
    if (this.state.mode === "local") this.video?.pause();
    else this.setCapturePlaying(false);
    this.update({ busy: true, error: null, isPlaying: false });
    try {
      const result = await api.post<WatchSessionEndResponse>(`/api/v1/watch/sessions/${encodeURIComponent(this.state.session.id)}/end`, { status: "completed", user_rating: rating, notes: this.state.notes.trim(), duration_watched_ms: this.state.durationWatchedMs });
      if (this.disposed) return;
      this.releasePlayback();
      this.update({ busy: false, phase: "ended", session: result.session, result, diaryDrafts: Object.fromEntries(result.diaries.map(diary => [diary.id, diary])), suggestion: null, activity: {}, danmaku: [] });
    } catch { if (!this.disposed) this.update({ busy: false, error: "手账暂时没有生成成功，房间与评价都还在。请检查服务后，再点一次结束陪看。" }); }
  }
  updateDiary(id: string, changes: Partial<WatchDiaryResult>): void {
    if (!this.state.diaryDrafts[id]) return;
    this.update({ diaryDrafts: { ...this.state.diaryDrafts, [id]: { ...this.state.diaryDrafts[id], ...changes } }, savedDiaryIds: this.state.savedDiaryIds.filter(saved => saved !== id) });
  }
  async saveDiary(id: string): Promise<void> {
    const draft = this.state.diaryDrafts[id];
    if (!draft || this.state.savingDiaryId) return;
    this.update({ savingDiaryId: id, error: null });
    try {
      const saved = await api.patch<Partial<WatchDiaryResult>>(`/api/v1/diaries/${encodeURIComponent(id)}`, { title: draft.title, summary: draft.summary, highlights: draft.highlights, user_rating: draft.user_rating ?? null, companion_review: draft.companion_review ?? null });
      if (this.disposed) return;
      const unchanged = this.state.diaryDrafts[id] === draft;
      this.update({ savingDiaryId: null, ...(unchanged ? { diaryDrafts: { ...this.state.diaryDrafts, [id]: { ...draft, ...saved } }, savedDiaryIds: [...this.state.savedDiaryIds.filter(item => item !== id), id] } : { notice: "上一版手账已保存；新修改还在，完成后再保存一次。" }) });
    } catch { if (!this.disposed) this.update({ savingDiaryId: null, error: "手账暂时没有保存成功。修改还在，请检查连接后重试。" }); }
  }
  reset(): void {
    this.releasePlayback();
    this.pendingDanmaku = [];
    this.previousGrid = null;
    this.lastUploadAt = -Infinity;
    this.update(initialState({ ...this.options, personas: this.state.personas, activePersonaId: this.state.selectedPersonaIds[0] }));
  }
  private releasePlayback(): void {
    ++this.captureRead;
    if (this.timer) clearInterval(this.timer);
    this.timer = null;
    this.closeSocket();
    this.releaseStream();
    if (this.state.videoUrl) URL.revokeObjectURL(this.state.videoUrl);
    this.update({ captureActive: false, captureStarting: false, videoUrl: null, isPlaying: false, connection: "offline" });
  }
  dispose(): void { this.disposed = true; ++this.subtitleRead; this.releasePlayback(); }
}

function formatPosition(ms: number): string {
  const seconds = Math.floor(Math.max(0, ms) / 1000);
  const minutes = Math.floor(seconds / 60);
  return `${minutes >= 60 ? `${Math.floor(minutes / 60)}:` : ""}${String(minutes % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}
function participants(state: WatchRoomState): WatchParticipant[] {
  return state.session?.participants ?? state.selectedPersonaIds.flatMap((id, role_order) => {
    const persona = state.personas.find(item => item.id === id);
    return persona ? [{ persona_id: persona.id, name: persona.name, avatar_asset_id: persona.avatar_asset_id, tagline: persona.tagline, role_order }] : [];
  });
}
function activityLabel(activity?: CompanionActivity): string {
  if (activity?.speaking) return "正在说话";
  if (activity?.stage === "thinking") return "在想了";
  if (activity?.stage === "tooling") return "查资料";
  if (activity?.stage === "streaming") return "正在回应";
  return EMOTION_LABELS[activity?.emotion ?? "neutral"];
}

function ModeControl({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  return <div className="watch-mode-control" role="group" aria-label="影伴插话频率">{MODES.map(mode => <button type="button" key={mode.value} aria-pressed={state.proactiveMode === mode.value} disabled={state.busy} title={mode.description} onClick={() => void controller.setProactiveMode(mode.value)}>{mode.label}</button>)}</div>;
}

function WatchViewport({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  const hasVideo = state.mode === "local" ? Boolean(state.videoUrl) : state.captureActive;
  const activeText = getActiveSubtitleText(state.cues, state.positionMs);
  return <div className="watch-viewport">
    {hasVideo ? <video key={state.mode} ref={controller.attachVideo} src={state.mode === "local" ? state.videoUrl ?? undefined : undefined} controls={state.mode === "local"} muted={state.mode === "capture"} autoPlay={state.mode === "capture"} playsInline preload="metadata" aria-label={state.mode === "local" ? "本地影片播放器" : "共享窗口画面预览"}
      onTimeUpdate={() => controller.syncPlayback()} onPlay={() => controller.syncPlayback(true)} onPause={() => controller.syncPlayback(true)} onSeeking={() => controller.syncPlayback(true)} onSeeked={() => controller.syncPlayback(true)} onLoadedMetadata={() => controller.syncPlayback(true)} onEnded={() => void controller.handleVideoEnded()}
      onError={() => controller.reportVideoError()} /> : <div className="watch-empty-frame"><Film size={42} strokeWidth={1.3} /><strong>{state.mode === "local" ? "把今晚的故事放进来" : "选一个窗口，一起看同一幕"}</strong><p>{state.mode === "local" ? "视频在本机播放，陪伴从这一刻开始。" : "只共享画面，不采集声音。随时可以停止共享。"}</p></div>}
    {state.phase === "watching" && state.danmakuEnabled && <div className="watch-danmaku-layer" aria-hidden="true">{state.danmaku.map(item => <div className="watch-danmaku" data-emotion={item.emotion} key={item.id} style={{ top: `${12 + item.lane * 13}%` } as CSSProperties}><span>{item.persona_name ?? "影伴"}</span>{item.text}</div>)}</div>}
    {activeText && <div className="watch-subtitle" role="status" aria-live="off"><Captions size={16} aria-hidden="true" /><span>{activeText}</span></div>}
    {state.phase === "watching" && <div className="watch-viewport-badge"><LockKeyhole size={12} />只聊眼前的故事</div>}
  </div>;
}

function WatchSetup({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  return <fieldset className="watch-setup-lock" disabled={state.busy} aria-label="影片与影伴设置"><div className="watch-setup">
    <section className="watch-source" aria-label="选择影片来源">
      <div className="watch-source-tabs" role="group" aria-label="陪看方式"><button type="button" aria-pressed={state.mode === "local"} onClick={() => controller.updateSetup({ mode: "local" })}><Clapperboard size={16} />本地放映室</button><button type="button" aria-pressed={state.mode === "capture"} onClick={() => controller.updateSetup({ mode: "capture" })}><MonitorUp size={16} />窗口/屏幕陪看</button></div>
      <WatchViewport state={state} controller={controller} />
      <div className="watch-source-actions">{state.mode === "local" ? <label className="watch-file-control"><span>选择本地视频</span><input type="file" accept="video/*" aria-label="选择本地视频" onChange={event => { const file = event.target.files?.[0]; if (file) controller.setVideoFile(file); }} /></label> : <div className="watch-capture-picker"><button className="watch-button watch-button-secondary" type="button" disabled={state.captureStarting} onClick={() => void controller.startCapture()}><MonitorUp size={16} />{state.captureStarting ? "等待你选择窗口…" : state.captureActive ? "重新选择共享窗口" : "选择要共享的窗口"}</button>{(state.captureActive || state.captureStarting) && <button className="watch-text-button" type="button" onClick={() => controller.stopCapture()}>停止共享</button>}</div>}</div>
      <label className="watch-file-control watch-subtitle-picker"><span>加载字幕（可选）</span><input type="file" accept=".srt,.ass,.ssa,.vtt" aria-label="加载字幕文件" onChange={event => void controller.setSubtitleFile(event.target.files?.[0] ?? null)} /></label>
      {state.subtitleName && <div className="watch-file-summary"><Captions size={14} /><span>{state.subtitleName} · 已读取 {state.cues.length} 条字幕</span><button className="watch-text-button" type="button" onClick={() => void controller.setSubtitleFile(null)}>移除</button></div>}
      <p className="watch-privacy-note"><LockKeyhole size={13} />视频文件不会上传；字幕用于防剧透索引，画面只在需要时采样。</p>
    </section>
    <section className="watch-setup-details" aria-label="陪看设置">
      <h2>今晚，和谁一起看？</h2><p className="watch-section-intro">选好故事与影伴，其余的交给这一段相处。</p>
      <label className="watch-field">影片名称<input value={state.title} maxLength={200} placeholder="例如：今晚想重温的电影" onChange={event => controller.updateSetup({ title: event.target.value })} /></label>
      <div className="watch-episode-fields"><label className="watch-field">季数（可选）<input type="number" min="1" step="1" value={state.season} placeholder="第几季" onChange={event => controller.updateSetup({ season: event.target.value })} /></label><label className="watch-field">集数（可选）<input type="number" min="1" step="1" value={state.episode} placeholder="第几集" onChange={event => controller.updateSetup({ episode: event.target.value })} /></label></div>
      {state.mode === "capture" && <label className="watch-field">影片当前进度（分:秒）<input value={state.captureProgress} inputMode="numeric" placeholder="例如 10:00" onChange={event => controller.updateSetup({ captureProgress: event.target.value })} /><small>共享画面无法读取原播放器时间，请先对齐，避免聊到后续情节。</small></label>}
      <fieldset className="watch-party-selector"><legend><Users size={15} />邀请影伴一起看<span>可多选</span></legend><div className="watch-persona-grid">{state.personas.map(persona => <label className={`watch-persona-card${state.selectedPersonaIds.includes(persona.id) ? " selected" : ""}`} key={persona.id}><input type="checkbox" checked={state.selectedPersonaIds.includes(persona.id)} onChange={() => controller.togglePersona(persona.id)} aria-label={`邀请${persona.name}`} /><BuiltinPortraitStage assetId={persona.avatar_asset_id} mode="thumb" className="watch-persona-portrait" /><strong>{persona.name}</strong><small>{persona.tagline}</small></label>)}</div>{!state.personas.length && <div className="watch-persona-empty"><p>{state.loadingPersonas ? "正在邀请你的影伴…" : "还没有影伴。可以先到陪伴舞台创建一位，或重新加载。"}</p><button className="watch-text-button" type="button" disabled={state.loadingPersonas} onClick={() => void controller.loadPersonas()}>重新加载影伴</button></div>}</fieldset>
      <div className="watch-frequency-setting"><span>今晚的相处节奏</span><ModeControl state={state} controller={controller} /><small>{MODES.find(mode => mode.value === state.proactiveMode)?.description}</small></div>
      <button className="watch-button watch-button-primary watch-start-button" type="button" disabled={state.busy || !state.selectedPersonaIds.length || (state.mode === "local" && !state.videoUrl) || (state.mode === "capture" && !state.captureActive)} onClick={() => void controller.startSession()}><Play size={16} />{state.busy ? "正在布置放映室…" : "开始陪看"}</button>
      <p className="watch-start-note">{state.selectedPersonaIds.length ? `已邀请 ${state.selectedPersonaIds.length} 位影伴。可以随时调整插话频率。` : "至少邀请一位影伴，再开始陪看。"}</p>
    </section>
  </div></fieldset>;
}

function CompanionStrip({ state }: { state: WatchRoomState }) {
  return <section className="watch-companion-strip" aria-label="房间里的影伴">{participants(state).map(participant => {
    const activity = state.activity[participant.persona_id];
    const command: AvatarCommand = { emotion: activity?.stage === "thinking" ? "thinking" : activity?.emotion ?? "neutral", intensity: 0.55, gesture: "none", look_at: "screen", speaking: activity?.speaking ?? false };
    return <div className="watch-companion" key={participant.persona_id} data-speaking={activity?.speaking ?? false}><BuiltinPortraitStage assetId={participant.avatar_asset_id} command={command} mouthOpen={activity?.speaking ? 0.3 : 0} mode="thumb" className="watch-strip-portrait" /><div><strong>{participant.name}</strong><span className={activity?.stage ? "watch-activity active" : "watch-activity"} data-emotion={command.emotion}>{activityLabel(activity)}</span></div></div>;
  })}</section>;
}

function ControlSuggestion({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  const suggestion = state.suggestion;
  if (!suggestion) return null;
  const action = suggestion.action === "pause" ? "暂停影片" : `回退 ${Math.round(Math.abs(suggestion.delta_ms ?? -8000) / 1000)} 秒`;
  return <div className="watch-control-toast" role="status"><div><strong>{suggestion.persona_name ?? "影伴"}想和你聊聊</strong><p>{suggestion.reason}</p>{state.mode === "capture" && <small>共享窗口不能代为控制，请到原播放器暂停或回退。</small>}</div><button className="watch-button watch-button-secondary" type="button" onClick={() => controller.applyControlSuggestion()}>{state.mode === "capture" ? "我去原播放器操作" : action}</button><button className="watch-icon-button" type="button" aria-label="忽略影片控制建议" onClick={() => controller.dismissSuggestion()}><X size={15} /></button></div>;
}

function RoomChat({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  const roomParticipants = participants(state);
  return <aside className="watch-chat" aria-label="房间聊天"><header><div><MessageCircle size={17} /><h2>边看边聊</h2></div><span>{roomParticipants.length} 位影伴</span></header><p className="watch-chat-lock"><LockKeyhole size={12} />防剧透进度锁 · {formatPosition(state.positionMs)}</p>
    <div className="watch-chat-log" role="log" aria-label="房间聊天记录" aria-live="polite" aria-relevant="additions text">{state.messages.filter(message => message.playbackMs <= state.positionMs).map(message => <article className={`watch-chat-message ${message.role}`} key={message.id}><div><strong>{message.name}</strong><time>{formatPosition(message.playbackMs)}</time></div><p>{message.text}{message.streaming && <span className="watch-streaming-mark" aria-label="正在回应" />}</p></article>)}{!state.messages.length && <div className="watch-chat-empty"><MessageCircle size={24} /><p>这一幕让你想到什么？</p><span>和一位影伴聊，或让大家都说说看。</span></div>}</div>
    <div className="watch-thinking-status" role="status">{roomParticipants.filter(participant => state.activity[participant.persona_id]?.stage).map(participant => <span key={participant.persona_id}>{participant.name} · {activityLabel(state.activity[participant.persona_id])}</span>)}</div>
    <form className="watch-chat-form" onSubmit={event => { event.preventDefault(); controller.sendChat(); }}><label>聊给谁听<select value={state.targetPersonaId} onChange={event => controller.updateSetup({ targetPersonaId: event.target.value })}><option value="">所有影伴</option>{roomParticipants.map(participant => <option value={participant.persona_id} key={participant.persona_id}>{participant.name}</option>)}</select></label><textarea rows={3} maxLength={2000} value={state.draftChat} placeholder="聊聊眼前这一幕…" aria-label="给影伴的消息" onChange={event => controller.updateSetup({ draftChat: event.target.value })} /><button className="watch-button watch-button-primary" type="submit" disabled={!state.draftChat.trim() || state.connection !== "online"}><Send size={14} />发送</button></form>
  </aside>;
}

function ActiveTheater({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  const media = state.session!.media_ref;
  const { vision } = state;
  return <>
    <div className="watch-session-header"><div><h2>{media.title}</h2><p>{media.season != null ? `第 ${media.season} 季 ` : ""}{media.episode != null ? `第 ${media.episode} 集 · ` : ""}{state.mode === "local" ? "本地放映室" : "窗口/屏幕陪看"}<span> · {formatPosition(state.positionMs)}{state.durationMs ? ` / ${formatPosition(state.durationMs)}` : ""}</span></p></div><div className="watch-session-actions"><ModeControl state={state} controller={controller} /><button className="watch-icon-button" type="button" aria-label={state.chatOpen ? "收起房间聊天" : "打开房间聊天"} aria-expanded={state.chatOpen} onClick={() => controller.updateSetup({ chatOpen: !state.chatOpen })}><MessageCircle size={19} /></button></div></div>
    <div className={`watch-theater-layout${state.chatOpen ? " with-chat" : ""}`}><main className="watch-theater-main"><WatchViewport state={state} controller={controller} /><ControlSuggestion state={state} controller={controller} />
      <div className="watch-playback-toolbar"><label className="watch-danmaku-toggle"><input type="checkbox" checked={state.danmakuEnabled} onChange={event => controller.updateSetup({ danmakuEnabled: event.target.checked })} />浮动弹幕</label>
        <button className="watch-button watch-button-quiet" type="button" disabled={state.connection !== "online" || vision?.status === "waiting" || (state.mode === "capture" && !state.captureActive)} onClick={() => controller.captureFrame("user_ask")}><Eye size={15} />看一眼当前画面</button>
        <span className="watch-frame-stats" title="8×8 亮度帧差阈值 12%，两次自动上传至少间隔 3 秒">已发送 {state.captureStats.uploaded} 帧 · 跳过 {state.captureStats.skipped} 帧{state.captureStats.lastDiff !== null ? ` · 上次变化 ${Math.round(state.captureStats.lastDiff * 100)}%` : ""}</span>
        {state.cues.length > 0 && <small>导入字幕 · {getActiveSubtitleText(state.cues, state.positionMs) ? "当前有对白" : "当前暂无字幕"}</small>}
        {vision && <small role="status">{formatPosition(vision.positionMs)} · {vision.status === "waiting" ? "等待识别结果，返回后再问这一帧。"
          : vision.status === "unconfirmed" ? "未收到识别反馈，请检查连接或重试。"
          : vision.status === "ready" && vision.source
            ? `${vision.source === "hard" ? "已读到硬字幕，可能有误" : vision.source === "imported" ? "以导入字幕为准" : "未读到清晰硬字幕"} · ${vision.hasDescription ? "已返回画面描述" : "暂无画面描述"}（${vision.durationMs} ms）`
            : `${VISION_HINTS[vision.status]}（${vision.durationMs} ms）`}</small>}
      </div>
      {state.mode === "capture" && <div className="watch-capture-alignment">
        <label>对齐原影片进度<input value={state.captureProgress} placeholder="分:秒" aria-label="原影片当前进度" onChange={event => controller.updateSetup({ captureProgress: event.target.value })} /></label>
        <button className="watch-button watch-button-quiet" type="button" disabled={state.busy} onClick={() => controller.alignCaptureProgress()}>对齐进度</button>
        <button className="watch-button watch-button-quiet" type="button" disabled={!state.captureActive || state.busy} onClick={() => controller.setCapturePlaying(!state.isPlaying)}>{state.isPlaying ? <Pause size={14} /> : <Play size={14} />}{state.isPlaying ? "我暂停了" : "我继续播放了"}</button>
        <button className="watch-button watch-button-quiet" type="button" disabled={state.busy} onClick={() => controller.seekCapture(-15_000)}>回退 15 秒</button>
        <button className="watch-button watch-button-quiet" type="button" disabled={state.busy} onClick={() => controller.seekCapture(15_000)}>快进 15 秒</button>
        <button className="watch-text-button" type="button" onClick={() => void controller.startCapture()}>{state.captureActive ? "换个共享窗口" : "重新共享窗口"}</button>
        <p>这里只校准陪看时钟，不控制原播放器。请先在原窗口暂停或跳转，再同步这里的进度。</p>
      </div>}
      <CompanionStrip state={state} />
      <section className="watch-end-section"><details><summary>给这次陪看留句话（可选）</summary><div className="watch-end-fields"><label className="watch-field">你的评分（0–10）<input type="number" min="0" max="10" step="0.5" value={state.userRating} placeholder="可以先不打分" onChange={event => controller.updateSetup({ userRating: event.target.value })} /></label><label className="watch-field">想记下的感受<textarea rows={2} maxLength={1000} value={state.notes} placeholder="一个片段、一句话，或此刻的心情" onChange={event => controller.updateSetup({ notes: event.target.value })} /></label></div></details><button className="watch-button watch-button-secondary" type="button" disabled={state.busy} aria-busy={state.busy} onClick={() => void controller.endSession()}><Heart size={16} />{state.busy ? "正在整理共同回忆…" : "结束陪看并生成手账"}</button></section>
    </main>{state.chatOpen && <RoomChat state={state} controller={controller} />}</div>
  </>;
}

const BOND_STAGE_LABELS: Record<string, string> = { acquaintance: "初识同好", watch_buddy: "固定搭子", close_friend: "默契老友", soulmate_critic: "灵魂影伴", familiar: "多了一点默契" };
function bondMilestones(update: Record<string, unknown>): Array<{ title: string; description: string }> {
  const bond = record(update.bond) ?? update;
  const milestones = update.newly_unlocked ?? update.new_milestones ?? update.unlocked_milestones ?? bond.newly_unlocked ?? bond.new_milestones ?? (update.new_milestone ? [update.new_milestone] : []);
  if (!Array.isArray(milestones)) return [];
  return milestones.flatMap(item => {
    if (typeof item === "string") return [{ title: item === "first_watch" ? "第一次一起看电影" : "解锁了一段共同回忆", description: "新的相处，慢慢变成新的默契。" }];
    const milestone = record(item);
    return milestone && typeof milestone.title === "string" ? [{ title: milestone.title, description: typeof milestone.description === "string" ? milestone.description : "" }] : [];
  });
}

function WatchDiaries({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  return <div className="watch-diary-result"><div className="watch-result-heading"><div><h2>散场了，故事留了下来</h2><p>每位影伴都写下了自己的感受。你也可以把这些回忆改成喜欢的样子。</p></div><button className="watch-button watch-button-secondary" type="button" onClick={() => controller.reset()}><Clapperboard size={16} />再看一部</button></div>
    <div className="watch-diary-layout"><section className="watch-diaries" aria-label="本次观影手账">{Object.values(state.diaryDrafts).map(diary => { const companion = state.personas.find(persona => persona.id === diary.persona_id); return <article className="watch-diary" key={diary.id}><header><div><BuiltinPortraitStage assetId={companion?.avatar_asset_id} mode="thumb" className="watch-diary-portrait" /><div><h3>{companion?.name ?? "影伴"}的观影手账</h3><time>{diary.watched_date}{diary.episode_label ? ` · ${diary.episode_label}` : ""}</time></div></div>{state.savedDiaryIds.includes(diary.id) && <span className="watch-saved-status" role="status"><Check size={13} />已保存</span>}</header>
      <form onSubmit={event => { event.preventDefault(); void controller.saveDiary(diary.id); }}><label className="watch-field">手账标题<input required value={diary.title} maxLength={200} onChange={event => controller.updateDiary(diary.id, { title: event.target.value })} /></label><label className="watch-field">共同感受<textarea rows={4} value={diary.summary} onChange={event => controller.updateDiary(diary.id, { summary: event.target.value })} /></label><label className="watch-field">想记住的片段<textarea rows={2} value={diary.highlights.join("\n")} placeholder="每行记录一个片段" onChange={event => controller.updateDiary(diary.id, { highlights: event.target.value.split("\n") })} /></label>{diary.companion_review && <blockquote>{diary.companion_review}</blockquote>}<div className="watch-diary-footer"><span>{diary.user_rating != null ? `你的评分 ${diary.user_rating} · ` : ""}{diary.companion_rating != null ? `影伴评分 ${diary.companion_rating}` : ""}</span><button className="watch-button watch-button-secondary" type="submit" disabled={Boolean(state.savingDiaryId) || !diary.title.trim()}><Check size={15} />{state.savingDiaryId === diary.id ? "保存中…" : "保存手账"}</button></div></form></article>; })}{!Object.keys(state.diaryDrafts).length && <p className="watch-section-intro">这次陪看已结束。可以稍后到共同回忆里查看手账。</p>}</section>
      <aside className="watch-bond-results" aria-label="本次羁绊更新"><h2><Heart size={17} />默契，又近了一点</h2><p>真实的共同观影，会慢慢长成你们的关系。</p>{state.result?.bond_updates.map((update, index) => { const bond = record(update.bond) ?? update; const id = typeof update.persona_id === "string" ? update.persona_id : ""; const name = state.personas.find(persona => persona.id === id)?.name ?? "影伴"; const stage = typeof bond.bond_stage === "string" ? bond.bond_stage : typeof bond.stage === "string" ? bond.stage : ""; const milestones = bondMilestones(update); return <section className="watch-bond-update" key={`${id}-${index}`}><h3>{name}<span>{BOND_STAGE_LABELS[stage] ?? "羁绊已更新"}</span></h3>{typeof bond.total_watch_minutes === "number" && <p>已经一起看了 {bond.total_watch_minutes} 分钟</p>}{milestones.map((milestone, milestoneIndex) => <div className="watch-milestone" key={milestoneIndex}><Heart size={15} /><div><strong>{milestone.title}</strong>{milestone.description && <p>{milestone.description}</p>}</div></div>)}{!milestones.length && <p>又收好了一段共同回忆，下一次继续积攒默契。</p>}</section>; })}{!state.result?.bond_updates.length && <p>回忆已经留在手账里。下一次，再一起看。</p>}</aside>
    </div>
  </div>;
}

export function WatchRoomView({ state, controller }: { state: WatchRoomState; controller: WatchRoomController }) {
  return <div className="page-content watch-room"><header className="page-heading watch-page-heading"><div><h1>陪看影院</h1><p>{state.phase === "setup" ? "把影片交给屏幕，把这一刻留给彼此。" : state.phase === "watching" ? "不提前知道结局，只和你一起看这一幕。" : "片尾之后，也有值得留下的共同回忆。"}</p></div>{state.phase === "watching" ? <div className="watch-connection" data-state={state.connection}><Radio size={14} />{state.connection === "online" ? "影伴都在这里" : state.connection === "connecting" ? "正在连接房间…" : "房间连接已断开"}{state.connection === "offline" && <button className="watch-text-button" type="button" onClick={() => controller.connectSocket()}>重新连接</button>}</div> : <span className="watch-spoiler-promise"><LockKeyhole size={14} />防剧透陪伴</span>}</header>
    {(state.error || state.notice) && <div className={`watch-notice${state.error ? " error" : ""}`} role={state.error ? "alert" : "status"}><span>{state.error ?? state.notice}</span><button className="watch-icon-button" type="button" aria-label="关闭提示" onClick={() => controller.clearError()}><X size={15} /></button></div>}
    {state.phase === "setup" ? <WatchSetup state={state} controller={controller} /> : state.phase === "watching" ? <ActiveTheater state={state} controller={controller} /> : <WatchDiaries state={state} controller={controller} />}
  </div>;
}

export function WatchRoomPage() {
  const personas = useAppStore(state => state.personas);
  const activePersonaId = useAppStore(state => state.activePersonaId);
  const baseUrl = useAppStore(state => state.baseUrl);
  const token = useAppStore(state => state.token);
  const useTools = useAppStore(state => state.toolsEnabled);
  const [controller] = useState(() => new WatchRoomController({ personas, activePersonaId, baseUrl, token, useTools }));
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);
  useEffect(() => { controller.activate(); void controller.loadPersonas(); return () => controller.dispose(); }, [controller]);
  useEffect(() => { controller.setPersonas(personas); }, [controller, personas]);
  useEffect(() => { controller.setConfiguration(baseUrl, token, useTools); }, [controller, baseUrl, token, useTools]);
  return <WatchRoomView controller={controller} state={state} />;
}
