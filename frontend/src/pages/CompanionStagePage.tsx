import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowRight, AudioLines, Check, CheckCircle2, ChevronDown, Globe2, Mic, MicOff, Plus, Send, Settings2, Sparkles, Square, Volume2, VolumeX, X } from "lucide-react";
import { api, buildWsUrl, createWsEnvelope, type AvatarAsset, type AvatarCommand, type Persona, type ToolCall, type WsEnvelope } from "../api/client";
import type { ChatStatusEvent } from "../api/watchTypes";
import { AvatarStage } from "../avatar/AvatarStage";
import { BuiltinPortraitStage } from "../avatar/BuiltinPortraitStage";
import { BUILTIN_PORTRAIT_ORDER, formatAssetOptionLabel, getBuiltinMetaByAssetId } from "../avatar/portraitRegistry";
import { ChatMarkdown } from "../components/ChatMarkdown";
import { isChatTurnStage, pendingTurnLabel, useAppStore } from "../stores/appStore";
import { AudioPlayer } from "../voice/AudioPlayer";
import { SpeechInput } from "../voice/SpeechInput";
import { VadMonitor } from "../voice/VadMonitor";
import "../components/McpSettingsPanel.css";

function ToolCallStrip({ calls, pending = false }: { calls: ToolCall[]; pending?: boolean }) {
  if (calls.length === 0) return null;
  return <div className={pending ? "tool-call-strip pending" : "tool-call-strip"} role="status" aria-live="polite" aria-label="资料核对状态">{calls.map(call => {
    const server = call.server_name || call.tool_name;
    const duration = typeof call.duration_ms === "number" ? ` · ${(call.duration_ms / 1000).toFixed(1)}s` : "";
    const text = call.status === "running" ? `正在通过 ${server} 核对资料…`
      : call.status === "done" ? `已通过 ${server} 核对${duration}` : `${server} 核对未完成${duration}`;
    return <span key={call.call_id} className={`tool-call-status ${call.status}`} title={call.summary || call.tool_name}>{call.status === "done" ? <CheckCircle2 size={12} /> : call.status === "error" ? <AlertTriangle size={12} /> : <Globe2 size={12} />}<span>{text}</span></span>;
  })}</div>;
}

interface ChatPayload { text?: string; full_text?: string; turn_id?: string; delta?: string; emotion?: AvatarCommand["emotion"]; }
interface ChatStatusPayload { turn_id?: unknown; stage?: unknown; message?: unknown }

export function parseChatStatusEvent(payload: unknown): ChatStatusEvent | null {
  if (!payload || typeof payload !== "object") return null;
  const data = payload as ChatStatusPayload;
  if (typeof data.turn_id !== "string" || !data.turn_id.trim() || !isChatTurnStage(data.stage)) return null;
  return {
    turn_id: data.turn_id.trim(),
    stage: data.stage,
    ...(typeof data.message === "string" ? { message: data.message } : {}),
  };
}

interface PersonaDraft {
  name: string;
  tagline: string;
  system_persona: string;
  speaking_style: string;
  watch_chattiness: Persona["watch_chattiness"];
  user_nickname: string;
  avatar_asset_id: string;
  tts_voice: string;
}
const emptyDraft: PersonaDraft = {
  name: "",
  tagline: "",
  system_persona: "",
  speaking_style: "",
  watch_chattiness: "balanced",
  user_nickname: "",
  avatar_asset_id: "builtin-default-3d",
  tts_voice: "zh-CN-XiaoxiaoNeural",
};
const makeId = (): string => typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`;

export async function resolveSpeechCapturePlan(signal: AbortSignal): Promise<"browser" | "backend-default" | "backend-wav" | null> {
  try {
    const status = await api.getLocalAiStatus(false, signal);
    const provider = status?.active_routing?.stt_provider;
    if (signal.aborted || typeof provider !== "string") return null;
    if (provider === "local_sherpa") return "backend-wav";
    return SpeechInput.isSpeechRecognitionAvailable() ? "browser" : "backend-default";
  } catch {
    // Browser recognition may send audio off device. Never guess when routing is unavailable.
    return null;
  }
}

export function CompanionStagePage() {
  const baseUrl = useAppStore(state => state.baseUrl); const token = useAppStore(state => state.token);
  const personas = useAppStore(state => state.personas); const activePersonaId = useAppStore(state => state.activePersonaId);
  const messages = useAppStore(state => state.messages); const command = useAppStore(state => state.avatarCommand);
  const pendingTurn = useAppStore(state => state.pendingTurn);
  const mouthOpen = useAppStore(state => state.mouthOpen); const connected = useAppStore(state => state.connected);
  const ttsEnabled = useAppStore(state => state.ttsEnabled); const banner = useAppStore(state => state.banner);
  const toolsEnabled = useAppStore(state => state.toolsEnabled); const toolCalls = useAppStore(state => state.toolCalls);
  const setToolsEnabled = useAppStore(state => state.setToolsEnabled); const updateToolCall = useAppStore(state => state.updateToolCall);
  const setPersonas = useAppStore(state => state.setPersonas); const selectPersona = useAppStore(state => state.selectPersona);
  const appendMessage = useAppStore(state => state.appendMessage); const appendDelta = useAppStore(state => state.appendDelta);
  const finishTurn = useAppStore(state => state.finishTurn); const setAvatarCommand = useAppStore(state => state.setAvatarCommand);
  const setConnected = useAppStore(state => state.setConnected); const setTtsEnabled = useAppStore(state => state.setTtsEnabled); const setBanner = useAppStore(state => state.setBanner);
  const beginPendingTurn = useAppStore(state => state.beginPendingTurn);
  const [assets, setAssets] = useState<AvatarAsset[]>([]); const [draft, setDraft] = useState("");
  const [episode, setEpisode] = useState({ title: "", season: "", episode: "" });
  const [showPersonaForm, setShowPersonaForm] = useState(false); const [personaDraft, setPersonaDraft] = useState<PersonaDraft>(emptyDraft);
  const [editingPersona, setEditingPersona] = useState(false); const [savingPersona, setSavingPersona] = useState(false);
  const [listening, setListening] = useState(false); const [recording, setRecording] = useState(false);
  const [vadEnabled, setVadEnabled] = useState(false);
  const [speechNotice, setSpeechNotice] = useState<string | null>(null);
  const socketRef = useRef<WebSocket | null>(null); const audioRef = useRef<AudioPlayer | null>(null);
  const speechRef = useRef<SpeechInput | null>(null); const activeTurnRef = useRef<string | null>(null);
  const pendingSpeechRef = useRef<AbortController | null>(null);
  const [checkingSpeech, setCheckingSpeech] = useState(false);
  const ignoredTurnsRef = useRef<Set<string>>(new Set());
  const listeningRef = useRef(false); const recordingRef = useRef(false); const vadRef = useRef<VadMonitor | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const activePersona = useMemo(() => personas.find(persona => persona.id === activePersonaId) ?? null, [personas, activePersonaId]);
  const activeAvatar = useMemo(() => assets.find(asset => asset.id === activePersona?.avatar_asset_id) ?? null, [assets, activePersona?.avatar_asset_id]);
  const pendingToolTurns = useMemo(() => Object.entries(toolCalls).filter(([turnId]) => !messages.some(message => message.role === "assistant" && message.id === turnId)), [toolCalls, messages]);
  const showPendingTurn = pendingTurn !== null && !messages.some(message => message.role === "assistant" && message.id === pendingTurn.turnId && message.content.trim().length > 0);
  const thinkingLabel = pendingTurn ? pendingTurnLabel(pendingTurn.stage, pendingTurn.message) : "";
  const commandIsThinking = command.emotion === "thinking";
  const builtinShortcuts = useMemo(
    () => BUILTIN_PORTRAIT_ORDER.flatMap(meta => {
      const persona = personas.find(item => item.id === meta.defaultPersonaId);
      return persona ? [{ persona, meta }] : [];
    }),
    [personas],
  );
  const activeTagline = useMemo(() => {
    if (!activePersona) return "";
    if (activePersona.tagline?.trim()) return activePersona.tagline.trim();
    const isBuiltinCast = builtinShortcuts.some(item => item.persona.id === activePersona.id);
    return isBuiltinCast ? getBuiltinMetaByAssetId(activePersona.avatar_asset_id).subtitle : "";
  }, [activePersona, builtinShortcuts]);
  const avatarOptions = useMemo<AvatarAsset[]>(() => {
    if (assets.length > 0) return assets;
    return BUILTIN_PORTRAIT_ORDER.map(meta => ({
      id: meta.assetId,
      name: meta.stageTitle,
      format: "builtin_procedural" as const,
      entry_path: "",
      is_builtin: true,
      expression_map: {},
    }));
  }, [assets]);

  useEffect(() => {
    let alive = true;
    void api.get<Persona[]>("/api/v1/personas").then(items => { if (alive) setPersonas(items); }).catch(error => { if (alive) setBanner(error instanceof Error ? error.message : "角色列表暂不可用"); });
    void api.get<{ avatars: AvatarAsset[] }>("/api/v1/avatars").then(result => { if (alive) setAssets(result.avatars ?? []); }).catch(() => undefined);
    return () => { alive = false; };
  }, [baseUrl, token, setPersonas, setBanner]);

  useEffect(() => {
    const speech = new SpeechInput();
    speechRef.current = speech;
    changeListening(false);
    changeRecording(false);
    setCheckingSpeech(false);
    setSpeechNotice(null);
    return () => {
      pendingSpeechRef.current?.abort();
      pendingSpeechRef.current = null;
      speechRef.current = null;
      speech.cancelRecording();
      speech.stop();
    };
  }, [baseUrl, token, activePersonaId]);

  useEffect(() => { messagesEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, toolCalls, pendingTurn]);

  useEffect(() => {
    audioRef.current?.dispose();
    const player = new AudioPlayer(level => useAppStore.getState().setMouthOpen(level)); audioRef.current = player;
    if (!activePersonaId) { setConnected(false); return () => player.dispose(); }
    const socket = new WebSocket(buildWsUrl(baseUrl, activePersonaId, token)); socketRef.current = socket;
    socket.onopen = () => { setConnected(true); setBanner(null); };
    socket.onclose = () => { setConnected(false); };
    socket.onerror = () => { setBanner("连接影伴服务失败，请检查服务状态与鉴权设置。"); activeTurnRef.current = null; useAppStore.getState().clearPendingTurn(); };
    socket.onmessage = event => {
      if (socketRef.current !== socket || useAppStore.getState().activePersonaId !== activePersonaId) return;
      try {
        const envelope = JSON.parse(String(event.data)) as WsEnvelope<Record<string, unknown>>; const payload = envelope.payload;
        const eventTurnId = payload && typeof payload.turn_id === "string" ? payload.turn_id : null;
        if (eventTurnId && ignoredTurnsRef.current.has(eventTurnId)) {
          if (envelope.type === "chat.done") ignoredTurnsRef.current.delete(eventTurnId);
          return;
        }
        if (envelope.type === "chat.status") {
          const status = parseChatStatusEvent(payload);
          if (status) { activeTurnRef.current = status.turn_id; useAppStore.getState().applyChatStatus(status); }
        }
        else if (envelope.type === "chat.delta") {
          const data = payload as ChatPayload;
          if (data.turn_id && data.delta) {
            activeTurnRef.current = data.turn_id;
            const store = useAppStore.getState();
            store.markTurnStreaming(data.turn_id);
            appendDelta(data.turn_id, data.delta);
          }
        }
        else if (envelope.type === "chat.done") {
          const data = payload as ChatPayload & { interrupted?: boolean };
          const store = useAppStore.getState();
          if (data.turn_id) {
            const pendingId = store.pendingTurn?.turnId ?? null;
            const anotherTurnActive = (activeTurnRef.current !== null && activeTurnRef.current !== data.turn_id)
              || (pendingId !== null && pendingId !== data.turn_id);
            if (activeTurnRef.current === data.turn_id) activeTurnRef.current = null;
            if (anotherTurnActive) return;
            if (data.interrupted === true) store.clearPendingTurn();
            else if (data.full_text !== undefined) finishTurn(data.turn_id, data.full_text, data.emotion);
            else store.clearPendingTurn();
          } else {
            activeTurnRef.current = null;
            store.clearPendingTurn();
          }
        }
        else if (envelope.type === "avatar.command") setAvatarCommand(payload as unknown as AvatarCommand);
        else if (envelope.type === "tool.call") updateToolCall(payload as unknown as ToolCall);
        else if (envelope.type === "voice.chunk") { audioRef.current?.enqueue(payload as { audio_base64: string; format?: string; seq?: number; text?: string }); }
        else if (envelope.type === "error") { const data = payload as { message?: string }; setBanner(data.message ?? "会话出现问题，请稍后重试。"); activeTurnRef.current = null; useAppStore.getState().clearPendingTurn(); }
        else if (envelope.type === "memory.updated") { setSpeechNotice("这段对话已写入共同记忆。"); window.setTimeout(() => setSpeechNotice(null), 3400); }
      } catch { setBanner("收到无法识别的会话消息，请刷新后重试。"); }
    };
    return () => { socket.close(); if (socketRef.current === socket) socketRef.current = null; player.dispose(); activeTurnRef.current = null; ignoredTurnsRef.current.clear(); setConnected(false); };
  }, [baseUrl, token, activePersonaId, appendDelta, finishTurn, setAvatarCommand, updateToolCall, setBanner, setConnected]);

  useEffect(() => {
    if (!vadEnabled) return;
    if (!connected) { setVadEnabled(false); return; }
    const monitor = new VadMonitor({
      onSpeechStart: () => {
        const state = useAppStore.getState();
        if (!state.pendingTurn && state.mouthOpen <= 0.04) return;
        interrupt();
        beginVoiceCapture();
      },
    });
    vadRef.current = monitor;
    let alive = true;
    void monitor.start().then(() => {
      if (alive) setSpeechNotice("实时打断已开启：说话即可打断影伴。");
    }).catch(error => {
      if (!alive) return;
      if (vadRef.current === monitor) vadRef.current = null;
      setSpeechNotice(error instanceof Error ? error.message : "无法开启实时打断，请检查麦克风权限。");
      setVadEnabled(false);
    });
    return () => {
      alive = false;
      monitor.stop();
      if (vadRef.current === monitor) vadRef.current = null;
    };
  }, [vadEnabled, connected]);

  function changeListening(value: boolean): void {
    listeningRef.current = value;
    setListening(value);
  }

  function changeRecording(value: boolean): void {
    recordingRef.current = value;
    setRecording(value);
  }

  function sendMessage(event?: FormEvent): void {
    event?.preventDefault(); const text = draft.trim(); if (!text) return;
    const socket = socketRef.current; if (!socket || socket.readyState !== WebSocket.OPEN) { setBanner("影伴尚未连接，请稍候或检查服务设置。"); return; }
    const previousTurn = useAppStore.getState().pendingTurn;
    if (previousTurn) ignoredTurnsRef.current.add(previousTurn.turnId);
    if (activeTurnRef.current) ignoredTurnsRef.current.add(activeTurnRef.current);
    const id = makeId(); activeTurnRef.current = id;
    beginPendingTurn(id, activePersona?.name ?? "影伴");
    appendMessage({ id: `user-${id}`, role: "user", content: text, createdAt: Date.now() });
    const episodeProgress = episode.title.trim() ? { title: episode.title.trim(), season: Number(episode.season) || null, episode: Number(episode.episode) || null } : null;
    const payload: Record<string, unknown> = { text, request_tts: ttsEnabled, use_tools: toolsEnabled, episode_progress: episodeProgress };
    try {
      socket.send(JSON.stringify(createWsEnvelope("chat.send", payload, id)));
      setDraft(""); setBanner(null);
    } catch {
      activeTurnRef.current = null; useAppStore.getState().clearPendingTurn();
      setBanner("消息未能发送，请检查连接后重试。");
    }
  }

  function interrupt(): void {
    audioRef.current?.interrupt();
    const state = useAppStore.getState();
    const turnId = activeTurnRef.current ?? state.pendingTurn?.turnId ?? null;
    const socket = socketRef.current;
    if (turnId) ignoredTurnsRef.current.add(turnId);
    if (state.pendingTurn) ignoredTurnsRef.current.add(state.pendingTurn.turnId);
    if (turnId && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(createWsEnvelope("audio.interrupt", { turn_id: turnId })));
    activeTurnRef.current = null;
    state.setMouthOpen(0);
    state.clearPendingTurn();
  }

  async function beginVoiceCapture(): Promise<void> {
    const speech = speechRef.current;
    if (!speech || pendingSpeechRef.current || listeningRef.current || recordingRef.current) return;
    const request = new AbortController();
    pendingSpeechRef.current = request;
    setCheckingSpeech(true);
    setSpeechNotice("正在确认听写方式，再按一次可取消。");
    const timer = window.setTimeout(() => request.abort(), 8000);
    const plan = await resolveSpeechCapturePlan(request.signal);
    window.clearTimeout(timer);
    if (pendingSpeechRef.current !== request || speechRef.current !== speech) return;
    pendingSpeechRef.current = null;
    setCheckingSpeech(false);
    if (!plan || request.signal.aborted) {
      setSpeechNotice("无法确认听写方式，未启动录音。请检查影伴连接后重试。");
      return;
    }
    if (plan === "browser") {
      const started = speech.start(text => {
        if (speechRef.current !== speech) return;
        setDraft(text); changeListening(false);
      }, message => {
        if (speechRef.current !== speech) return;
        setSpeechNotice(message); changeListening(false);
      });
      changeListening(started);
      setSpeechNotice(started ? "正在聆听，说完后会自动填入输入框。" : "浏览器语音识别不可用，请检查浏览器权限。");
      return;
    }
    changeRecording(true);
    setSpeechNotice("正在录音，再按一次结束并转写。");
    try {
      const result = await speech.recordWithBackend((blob, filename) => {
        if (speechRef.current !== speech) throw new Error("录音已取消");
        return api.transcribeAudio(blob, filename);
      }, plan === "backend-wav" ? "wav" : "webm");
      if (speechRef.current !== speech) return;
      if (result) setDraft(result);
      setSpeechNotice(result ? "识别完成，可编辑后发送。" : "没有识别到清晰语音。");
    } catch {
      if (speechRef.current === speech) setSpeechNotice("录音转写失败，请检查麦克风和听写设置。");
    } finally {
      if (speechRef.current === speech) changeRecording(false);
    }
  }

  function toggleMic(): void {
    if (pendingSpeechRef.current) {
      pendingSpeechRef.current.abort();
      pendingSpeechRef.current = null;
      setCheckingSpeech(false);
      setSpeechNotice("已取消听写。");
      return;
    }
    const speech = speechRef.current;
    if (!speech) return;
    if (listeningRef.current) { speech.stop(); changeListening(false); return; }
    if (recordingRef.current) { speech.stopRecording(); return; }
    void beginVoiceCapture();
  }

  function toggleVad(): void {
    if (vadEnabled) {
      vadRef.current?.stop(); vadRef.current = null;
      setVadEnabled(false);
      setSpeechNotice("实时打断已关闭。");
      return;
    }
    if (!connected) { setSpeechNotice("影伴尚未连接，暂时无法开启实时打断。"); return; }
    if (!VadMonitor.isSupported()) { setSpeechNotice("当前浏览器或 WebView 不支持实时打断，请检查麦克风权限与浏览器版本。"); return; }
    setSpeechNotice("正在请求麦克风权限，以开启实时打断…");
    setVadEnabled(true);
  }

  function openCreatePersona(): void { setPersonaDraft(emptyDraft); setEditingPersona(false); setShowPersonaForm(true); }
  function openEditPersona(): void {
    if (!activePersona) return;
    setPersonaDraft({
      name: activePersona.name,
      tagline: activePersona.tagline ?? "",
      system_persona: activePersona.system_persona ?? "",
      speaking_style: activePersona.speaking_style ?? "",
      watch_chattiness: activePersona.watch_chattiness ?? "balanced",
      user_nickname: activePersona.user_nickname ?? "",
      avatar_asset_id: activePersona.avatar_asset_id ?? "builtin-default-3d",
      tts_voice: activePersona.tts_voice ?? "zh-CN-XiaoxiaoNeural",
    });
    setEditingPersona(true); setShowPersonaForm(true);
  }
  async function savePersona(event: FormEvent): Promise<void> {
    event.preventDefault(); setSavingPersona(true);
    try {
      const data = editingPersona && activePersona ? await api.patch<Persona>(`/api/v1/personas/${encodeURIComponent(activePersona.id)}`, personaDraft) : await api.post<Persona>("/api/v1/personas", personaDraft);
      const next = editingPersona ? personas.map(persona => persona.id === data.id ? data : persona) : [...personas, data]; setPersonas(next); selectPersona(data.id); setShowPersonaForm(false); setBanner(null);
    } catch (error) { setBanner(error instanceof Error ? error.message : "角色保存失败"); } finally { setSavingPersona(false); }
  }

  return <div className="page-content companion-page">
    <header className="page-heading"><div><h1>今晚，想聊点什么？</h1><p>把影像、心情和那些还没说完的话，留给影伴慢慢记住。</p></div><div className={connected ? "connection-pill online" : "connection-pill"}><i />{connected ? "会话已连接" : "等待连接"}</div></header>
    {banner && <div className="notice notice-error" role="alert"><span>{banner}</span><button type="button" onClick={() => setBanner(null)} aria-label="关闭提示"><X size={14} /></button></div>}
    <div className="companion-grid">
      <div className="companion-left">
        {builtinShortcuts.length > 0 && (
          <section className="cast-switcher-section" aria-label="快速切换内置影伴">
            <div className="cast-switcher-grid">
              {builtinShortcuts.map(({ persona, meta }) => {
                const isActive = activePersonaId === persona.id;
                const assignedAsset = assets.find(item => item.id === persona.avatar_asset_id) ?? null;
                const badgeMeta = getBuiltinMetaByAssetId(persona.avatar_asset_id);
                const roleBadge = assignedAsset && assignedAsset.format !== "builtin_procedural"
                  ? (assignedAsset.format === "vrm" ? "VRM" : "2D")
                  : badgeMeta.roleTag;
                return (
                  <button
                    key={persona.id}
                    type="button"
                    className={isActive ? "cast-card is-active" : "cast-card"}
                    aria-pressed={isActive}
                    onClick={() => selectPersona(persona.id)}
                  >
                    <span className="cast-card-avatar">
                      <BuiltinPortraitStage assetId={persona.avatar_asset_id} mode="thumb" />
                    </span>
                    <span className="cast-card-meta">
                      <span className="cast-card-name-row">
                        <strong className="cast-card-name">{persona.name}</strong>
                        <span className="cast-card-tag">{roleBadge}</span>
                      </span>
                      <small className="cast-card-sub">{persona.tagline || badgeMeta.subtitle}</small>
                    </span>
                  </button>
                );
              })}
            </div>
          </section>
        )}
        <section className="persona-bar"><label htmlFor="persona-select">当前影伴</label><div className="persona-select-wrap"><select id="persona-select" value={activePersonaId ?? ""} onChange={event => selectPersona(event.target.value)}><option value="" disabled>选择一位影伴</option>{personas.map(persona => <option key={persona.id} value={persona.id}>{persona.name}</option>)}</select><ChevronDown size={15} /></div><button className="icon-button" onClick={openEditPersona} disabled={!activePersona} aria-label="编辑影伴"><Settings2 size={17} /></button><button className="icon-button add-persona" onClick={openCreatePersona} aria-label="创建影伴"><Plus size={17} /></button></section>
        {activeTagline && <p className="persona-tagline">{activeTagline}</p>}
        {showPersonaForm && <form className="persona-form panel" onSubmit={savePersona}><div className="inline-heading"><h2>{editingPersona ? "调整影伴设定" : "创建一位新影伴"}</h2><button type="button" className="text-button" onClick={() => setShowPersonaForm(false)}>收起</button></div><div className="form-grid"><label>名字<input required maxLength={120} value={personaDraft.name} onChange={event => setPersonaDraft({ ...personaDraft, name: event.target.value })} placeholder="比如：林间" /></label><label>称呼你<input value={personaDraft.user_nickname} onChange={event => setPersonaDraft({ ...personaDraft, user_nickname: event.target.value })} placeholder="怎么叫你" /></label><label className="wide">一句话印象<input value={personaDraft.tagline} onChange={event => setPersonaDraft({ ...personaDraft, tagline: event.target.value })} placeholder="一个会记得片尾曲的人" /></label><label>陪看节奏<select value={personaDraft.watch_chattiness} onChange={event => setPersonaDraft({ ...personaDraft, watch_chattiness: event.target.value as PersonaDraft["watch_chattiness"] })}><option value="quiet">安静陪伴</option><option value="balanced">自然交流</option><option value="chatty">热闹一点</option></select></label><label>形象外观<select value={personaDraft.avatar_asset_id} onChange={event => setPersonaDraft({ ...personaDraft, avatar_asset_id: event.target.value })}>{avatarOptions.map(asset => <option key={asset.id} value={asset.id}>{formatAssetOptionLabel(asset)}</option>)}</select></label><label className="wide">语音音色<input value={personaDraft.tts_voice} onChange={event => setPersonaDraft({ ...personaDraft, tts_voice: event.target.value })} /></label><label className="wide">性格与影评口味<textarea rows={2} value={personaDraft.system_persona} onChange={event => setPersonaDraft({ ...personaDraft, system_persona: event.target.value })} placeholder="喜欢的叙事、会避开的套路……" /></label></div><button className="button button-primary" disabled={savingPersona}><Check size={16} />{savingPersona ? "保存中…" : "保存设定"}</button></form>}
        <div className={commandIsThinking ? "stage-thinking-frame is-thinking" : "stage-thinking-frame"}>
          <AvatarStage asset={activeAvatar} fallbackAssetId={activePersona?.avatar_asset_id} baseUrl={baseUrl} token={token} command={command} mouthOpen={mouthOpen} onError={message => setSpeechNotice(message)} />
          {commandIsThinking && <span className="stage-thinking-badge" role="status" aria-label="影伴正在思考"><Sparkles className="stage-thinking-spark" size={12} aria-hidden="true" />正在思考</span>}
        </div>
        <div className="episode-progress"><span className="episode-title">陪看进度 <small>防剧透提示</small></span><div className="episode-fields"><input aria-label="剧名" value={episode.title} onChange={event => setEpisode({ ...episode, title: event.target.value })} placeholder="剧名 / 电影名" /><input aria-label="季" value={episode.season} onChange={event => setEpisode({ ...episode, season: event.target.value })} placeholder="季" inputMode="numeric" /><input aria-label="集" value={episode.episode} onChange={event => setEpisode({ ...episode, episode: event.target.value })} placeholder="集" inputMode="numeric" /></div><span className="episode-hint">只记录你当前看到的位置</span></div>
      </div>
      <section className="conversation-panel panel"><div className="conversation-heading"><div><h2>对话</h2><p>{activePersona ? `和 ${activePersona.name} 的这一刻` : "先挑一位影伴，开始今晚的谈话"}</p></div><div className="companion-tool-actions">
          <button type="button" role="switch" aria-checked={toolsEnabled} aria-label={toolsEnabled ? "关闭联网核对" : "开启联网核对"} className={toolsEnabled ? "sound-toggle tools-toggle is-on" : "sound-toggle tools-toggle"} onClick={() => setToolsEnabled(!toolsEnabled)} title={toolsEnabled ? "联网核对已开启：影伴可按需使用资料检索工具" : "联网核对已关闭：仅使用模型回复"}><Globe2 size={14} /><span>联网核对</span></button>
          <button type="button" className={ttsEnabled ? "sound-toggle is-on" : "sound-toggle"} onClick={() => setTtsEnabled(!ttsEnabled)} title={ttsEnabled ? "关闭语音回复" : "开启语音回复"}>{ttsEnabled ? <Volume2 size={16} /> : <VolumeX size={16} />}<span>语音回复</span></button>
        </div></div>
        <div className="chat-scroll">
          {messages.length === 0 && pendingToolTurns.length === 0 && !showPendingTurn ? (
            <div className="chat-empty"><span className="empty-mark"><Sparkles size={19} /></span><h3>对话从一个小问题开始</h3><p>聊聊刚看完的片子，或者说说今晚的心情。</p>{!activePersona && <button className="text-button" onClick={openCreatePersona}>创建第一位影伴 <ArrowRight size={13} /></button>}</div>
          ) : messages.map((message, index) => {
            const isAssistant = message.role === "assistant";
            return (
              <article key={`${message.id}-${index}`} className={`chat-message ${message.role === "user" ? "from-user" : "from-companion"}`}>
                <span className="chat-speaker">{message.role === "user" ? "我" : activePersona?.name ?? "影伴"}</span>
                {isAssistant && <ToolCallStrip calls={toolCalls[message.id] ?? []} />}
                {isAssistant ? (message.content ? <ChatMarkdown content={message.content} /> : <p><span className="typing-dots">正在想一想…</span></p>) : <p>{message.content || <span className="typing-dots">正在想一想…</span>}</p>}
              </article>
            );
          })}
          {pendingToolTurns.map(([turnId, calls]) => <ToolCallStrip key={turnId} calls={calls} pending />)}
          {showPendingTurn && pendingTurn && (
            <div className="thinking-bubble" role="status" aria-live="polite" aria-label="影伴正在思考" data-stage={pendingTurn.stage}>
              <span className="thinking-bubble-orb" aria-hidden="true"><Sparkles size={15} /></span>
              <div className="thinking-bubble-body">
                <span className="thinking-stage-label">{thinkingLabel}</span>
                <span className="thinking-wave" aria-hidden="true"><i className="thinking-wave-dot" /><i className="thinking-wave-dot" /><i className="thinking-wave-dot" /></span>
              </div>
              <button type="button" className="thinking-stop" onClick={interrupt}><Square size={11} aria-hidden="true" />停止</button>
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>
        {speechNotice && <div className="speech-notice" role="status">{speechNotice}</div>}
        <form className="chat-composer" onSubmit={sendMessage}><textarea value={draft} onChange={event => setDraft(event.target.value)} placeholder="写一句，或按住麦克风说出来…" aria-label="输入消息" rows={2} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); sendMessage(); } }} /><div className="composer-actions"><div><button type="button" className={listening || recording ? "icon-button mic-active" : "icon-button"} onClick={toggleMic} aria-label={checkingSpeech ? "取消听写" : listening || recording ? "停止录音" : "开始语音输入"}>{listening || recording ? <MicOff size={17} /> : <Mic size={17} />}</button><button type="button" className="icon-button interrupt-button" onClick={interrupt} disabled={!connected} aria-label="打断语音"><Square size={14} /></button><button type="button" role="switch" aria-checked={vadEnabled} aria-label={vadEnabled ? "关闭实时打断（VAD 通话）" : "开启实时打断（VAD 通话）"} className={vadEnabled ? "vad-toggle is-on" : "vad-toggle"} onClick={toggleVad} disabled={!connected} title={vadEnabled ? "VAD 通话已开启：说话会自动打断影伴" : "实时打断：检测到你的声音时自动打断影伴并开始语音输入"}><AudioLines size={14} aria-hidden="true" /><span>{vadEnabled ? "VAD 通话" : "实时打断"}</span></button><span className="composer-hint">Enter 发送 · Shift+Enter 换行</span></div><button className="button button-primary send-button" disabled={!draft.trim() || !connected}><Send size={15} />发送</button></div></form>
      </section>
    </div>
  </div>;
}
