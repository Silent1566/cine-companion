import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, buildWatchRoomWsUrl, configureClient, type AvatarAsset, type Persona } from "../api/client";
import type { WatchSession, WatchSessionCreatePayload, WatchSessionEndPayload, WatchSessionEndResponse } from "../api/watchTypes";
import { ChatMarkdown } from "../components/ChatMarkdown";
import { useAppStore } from "../stores/appStore";
import { advanceSpeechTrigger, computeRms, initialSpeechTriggerState, VadMonitor } from "../voice/VadMonitor";
import {
  applyEmbedHostMessage,
  applyEmbedSocketEnvelope,
  createEmbedViewState,
  defaultEmbedIdentity,
  EmbedAvatarView,
  isEmbedAvatarPath,
  parseEmbedConfig,
} from "./EmbedAvatarPage";
import { SpeechInput } from "../voice/SpeechInput";
import { CompanionStagePage, resolveSpeechCapturePlan } from "./CompanionStagePage";

const initialStore = useAppStore.getState();
const ying: Persona = {
  id: "persona-default", name: "小影", tagline: "温柔地陪你看", system_persona: "", speaking_style: "",
  watch_chattiness: "balanced", user_nickname: "你", avatar_asset_id: "builtin-default-3d", tts_voice: "zh-CN-XiaoxiaoNeural",
};
const che: Persona = { ...ying, id: "persona-male", name: "阿澈", avatar_asset_id: "builtin-male" };
const asset: AvatarAsset = {
  id: "builtin-default-3d", name: "内置 3D 形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {},
};

function resetStore(extra: Partial<ReturnType<typeof useAppStore.getState>> = {}): void {
  useAppStore.setState({
    ...initialStore,
    personas: [ying, che],
    activePersonaId: ying.id,
    messages: [],
    toolCalls: {},
    pendingTurn: null,
    avatarCommand: { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false },
    mouthOpen: 0,
    connected: false,
    ...extra,
  }, true);
}

function renderStage(): string {
  const runtime = React as unknown as { useSyncExternalStore: typeof React.useSyncExternalStore };
  const original = runtime.useSyncExternalStore;
  // Zustand's server snapshot is frozen at store creation; render the live store state for these UI assertions.
  runtime.useSyncExternalStore = ((_subscribe: unknown, getSnapshot: () => unknown) => getSnapshot()) as unknown as typeof React.useSyncExternalStore;
  try {
    return renderToStaticMarkup(<CompanionStagePage />);
  } finally {
    runtime.useSyncExternalStore = original;
  }
}

afterEach(() => {
  useAppStore.setState(initialStore, true);
  configureClient("", "");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("voice capture follows the active STT provider", () => {
  const respond = (payload: unknown) => vi.stubGlobal("fetch", vi.fn(async () => Response.json(payload)));

  it("routes local Sherpa to WAV without consulting browser speech", async () => {
    respond({ active_routing: { stt_provider: "local_sherpa" } });
    const browser = vi.spyOn(SpeechInput, "isSpeechRecognitionAvailable").mockReturnValue(true);
    await expect(resolveSpeechCapturePlan(new AbortController().signal)).resolves.toBe("backend-wav");
    expect(browser).not.toHaveBeenCalled();
  });

  it("preserves Web Speech and the WebM fallback for confirmed non-local settings", async () => {
    respond({ active_routing: { stt_provider: "" } });
    const browser = vi.spyOn(SpeechInput, "isSpeechRecognitionAvailable").mockReturnValue(true);
    await expect(resolveSpeechCapturePlan(new AbortController().signal)).resolves.toBe("browser");
    respond({ active_routing: { stt_provider: "cloud" } });
    browser.mockReturnValue(false);
    await expect(resolveSpeechCapturePlan(new AbortController().signal)).resolves.toBe("backend-default");
  });

  it("never enables speech when routing is missing or unreadable", async () => {
    const browser = vi.spyOn(SpeechInput, "isSpeechRecognitionAvailable").mockReturnValue(true);
    respond({ active_routing: {} });
    await expect(resolveSpeechCapturePlan(new AbortController().signal)).resolves.toBeNull();
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
    await expect(resolveSpeechCapturePlan(new AbortController().signal)).resolves.toBeNull();
    expect(browser).not.toHaveBeenCalled();
  });

  it("ignores a late status after a cancellation even if the transport ignores abort", async () => {
    const browser = vi.spyOn(SpeechInput, "isSpeechRecognitionAvailable").mockReturnValue(true);
    const request = new AbortController();
    const fetchStatus = vi.fn(async (_path: string, _init?: RequestInit) => Response.json({ active_routing: { stt_provider: "" } }));
    vi.stubGlobal("fetch", fetchStatus);
    const plan = resolveSpeechCapturePlan(request.signal);
    request.abort();
    await expect(plan).resolves.toBeNull();
    expect(fetchStatus.mock.calls[0][1]?.signal).toBe(request.signal);
    expect(browser).not.toHaveBeenCalled();
  });
});

describe("CompanionStage optimistic thinking and turn reconciliation", () => {
  it("sets a warm optimistic thinking turn and thinking avatar command immediately on begin", () => {
    resetStore();
    const before = Date.now();
    useAppStore.getState().beginPendingTurn("turn-1", "小影");
    const state = useAppStore.getState();
    expect(state.pendingTurn).toMatchObject({ turnId: "turn-1", stage: "thinking", message: "小影正在思考…" });
    expect(state.pendingTurn?.startedAt).toBeGreaterThanOrEqual(before);
    expect(state.avatarCommand).toEqual({ emotion: "thinking", intensity: 0.6, gesture: "tilt", look_at: "user", speaking: false });
  });

  it("renders an animated thinking bubble inside chat-scroll with a stop control and thinking stage badge", () => {
    resetStore();
    useAppStore.getState().beginPendingTurn("turn-1", "小影");
    const html = renderStage();
    expect(html).toContain("thinking-bubble");
    expect(html).toContain("thinking-wave");
    expect((html.match(/thinking-wave-dot/g) ?? []).length).toBe(3);
    expect(html).toContain("小影正在思考…");
    expect(html).toContain("停止");
    expect(html).toContain("stage-thinking-frame is-thinking");
    expect(html).toContain("stage-thinking-badge");
    expect(html).toContain("正在思考");
  });

  it("updates stage and canonical turn id from chat.status, then hides the placeholder once a delta arrives", () => {
    resetStore();
    const store = useAppStore.getState();
    store.beginPendingTurn("local-turn", "小影");
    store.applyChatStatus({ turn_id: "server-turn-7", stage: "tooling", message: "正在核对资料…" });
    expect(useAppStore.getState().pendingTurn).toMatchObject({ turnId: "server-turn-7", stage: "tooling", message: "正在核对资料…" });
    useAppStore.getState().markTurnStreaming("server-turn-7");
    expect(useAppStore.getState().pendingTurn).toMatchObject({ turnId: "server-turn-7", stage: "streaming" });
    let html = renderStage();
    expect(html).toContain("正在思考");
    useAppStore.getState().appendDelta("server-turn-7", "**今晚**适合看 *夜航*，记得看 \`片尾\`。");
    html = renderStage();
    expect(html).not.toContain("thinking-bubble");
    expect(html).toContain("<strong>今晚</strong>");
    expect(html).toContain("<em>夜航</em>");
    expect(html).toContain("<code>片尾</code>");
    expect(html).not.toContain("**今晚**");
    useAppStore.getState().finishTurn("server-turn-7", "**今晚**适合看 *夜航*，记得看 \`片尾\`。", "happy");
    expect(useAppStore.getState().pendingTurn).toBeNull();
    expect(useAppStore.getState().avatarCommand).toMatchObject({ emotion: "happy", speaking: false });
  });

  it("uses the stage fallback label when status omits a message and ignores invalid stages", () => {
    resetStore();
    useAppStore.getState().beginPendingTurn("turn-1", "小影");
    useAppStore.getState().applyChatStatus({ turn_id: "turn-1", stage: "tooling", message: "   " });
    expect(useAppStore.getState().pendingTurn).toMatchObject({ stage: "tooling", message: "正在核对资料…" });
    useAppStore.getState().applyChatStatus({ turn_id: "turn-1", stage: "invalid" as never });
    expect(useAppStore.getState().pendingTurn?.stage).toBe("tooling");
  });

  it("clears the pending turn and thinking pose on done, errors, interrupt, disconnect and persona switch", () => {
    resetStore();
    const store = () => useAppStore.getState();
    store().beginPendingTurn("t-done", "小影");
    store().finishTurn("t-done", "结束了。");
    expect(store().pendingTurn).toBeNull();
    expect(store().avatarCommand).toMatchObject({ emotion: "neutral", gesture: "none", speaking: false });

    store().beginPendingTurn("t-error", "小影");
    store().clearPendingTurn();
    expect(store().pendingTurn).toBeNull();
    expect(store().avatarCommand.emotion).toBe("neutral");

    store().beginPendingTurn("t-disconnect", "小影");
    store().setConnected(true);
    expect(store().pendingTurn?.turnId).toBe("t-disconnect");
    store().setMouthOpen(0.6);
    store().setConnected(false);
    expect(store().pendingTurn).toBeNull();
    expect(store().mouthOpen).toBe(0);
    expect(store().avatarCommand.emotion).toBe("neutral");

    store().beginPendingTurn("t-persona", "小影");
    store().selectPersona("persona-male");
    expect(store().pendingTurn).toBeNull();
    expect(store().avatarCommand.emotion).toBe("neutral");
    expect(store().messages).toEqual([]);
  });
});

describe("ChatMarkdown safe renderer", () => {
  it("renders paragraphs, bullet and numbered lists, bold, italic and inline code", () => {
    const content = [
      "你好 **小影**，今晚的 *推荐* 已经放在 \`片单\` 里。",
      "",
      "- 第一项 **重点**",
      "• 第二项 *轻松*",
      "",
      "1. 先看 \`夜航\`",
      "2. 再聊感受",
    ].join("\n");
    const html = renderToStaticMarkup(<ChatMarkdown content={content} />);
    expect(html).toContain("你好 <strong>小影</strong>，今晚的 <em>推荐</em> 已经放在 <code>片单</code> 里。");
    expect(html).toContain("<ul><li>第一项 <strong>重点</strong></li><li>第二项 <em>轻松</em></li></ul>");
    expect(html).toContain("<ol><li>先看 <code>夜航</code></li><li>再聊感受</li></ol>");
    expect(html).not.toContain("**");
    expect(html).not.toContain("\n");
  });

  it("escapes raw HTML and leaves unmatched markers as plain text", () => {
    const html = renderToStaticMarkup(<ChatMarkdown content={"<img src=x onerror=alert(1)> **未闭合 和 *单星*"} />);
    expect(html).not.toContain("<img");
    expect(html).not.toContain("<script");
    expect(html).toContain("&lt;img src=x onerror=alert(1)&gt;");
    expect(html).toContain("**未闭合");
    expect(html).toContain("<em>单星</em>");
  });
});

describe("real-time VAD monitor", () => {
  it("computes RMS energy and debounces sustained voice before triggering once per cooldown", () => {
    expect(computeRms(new Float32Array(0))).toBe(0);
    expect(computeRms(new Float32Array([0, 0, 0, 0]))).toBe(0);
    expect(computeRms(new Float32Array([1, -1, 1, -1]))).toBeCloseTo(1, 5);
    expect(computeRms(new Float32Array([0.1, -0.1]))).toBeCloseTo(0.1, 5);
    const config = { threshold: 0.05, debounceMs: 160, cooldownMs: 500 };
    let state = initialSpeechTriggerState();
    let step = advanceSpeechTrigger(state, 0.1, 1000, config);
    state = step.state;
    expect(step.triggered).toBe(false);
    step = advanceSpeechTrigger(state, 0.12, 1080, config);
    state = step.state;
    expect(step.triggered).toBe(false);
    step = advanceSpeechTrigger(state, 0.11, 1160, config);
    state = step.state;
    expect(step.triggered).toBe(true);
    step = advanceSpeechTrigger(state, 0.11, 1180, config);
    state = step.state;
    expect(step.triggered).toBe(false);
    state = advanceSpeechTrigger(state, 0.01, 1220, config).state;
    step = advanceSpeechTrigger(state, 0.1, 1600, config);
    state = step.state;
    expect(step.triggered).toBe(false);
    step = advanceSpeechTrigger(state, 0.1, 1760, config);
    expect(step.triggered).toBe(true);
  });

  it("samples the analyser, fires on sustained speech and releases tracks and AudioContext on stop", async () => {
    const track = { stop: vi.fn() };
    const source = { connect: vi.fn(), disconnect: vi.fn() };
    const analyser = {
      fftSize: 0, smoothingTimeConstant: 0, connect: vi.fn(), disconnect: vi.fn(),
      getFloatTimeDomainData: vi.fn((buffer: Float32Array) => buffer.fill(0.2)),
    };
    const contexts: FakeAudioContext[] = [];
    class FakeAudioContext {
      state: AudioContextState = "running";
      createMediaStreamSource = vi.fn(() => source);
      createAnalyser = vi.fn(() => analyser);
      close = vi.fn(async () => { this.state = "closed"; });
      constructor() { contexts.push(this); }
    }
    const getUserMedia = vi.fn(async () => ({ getTracks: () => [track] }));
    vi.stubGlobal("window", { AudioContext: FakeAudioContext });
    vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
    const frames = new Map<number, FrameRequestCallback>();
    let nextId = 1;
    const requestAnimationFrame = vi.fn((callback: FrameRequestCallback) => { const id = nextId++; frames.set(id, callback); return id; });
    const cancelAnimationFrame = vi.fn((id: number) => { frames.delete(id); });
    vi.stubGlobal("requestAnimationFrame", requestAnimationFrame);
    vi.stubGlobal("cancelAnimationFrame", cancelAnimationFrame);
    const runNextFrame = (timestamp: number) => {
      const next = frames.entries().next().value as [number, FrameRequestCallback] | undefined;
      if (!next) throw new Error("No scheduled animation frame");
      frames.delete(next[0]);
      next[1](timestamp);
    };
    const onSpeechStart = vi.fn();
    const onLevel = vi.fn();
    const monitor = new VadMonitor({ onSpeechStart, onLevel });
    try {
      await monitor.start();
      expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
      expect(frameCount(requestAnimationFrame)).toBe(1);
      runNextFrame(1000);
      expect(onLevel).toHaveBeenCalled();
      runNextFrame(1100);
      expect(onSpeechStart).not.toHaveBeenCalled();
      runNextFrame(1170);
      expect(onSpeechStart).toHaveBeenCalledTimes(1);
      runNextFrame(1200);
      expect(onSpeechStart).toHaveBeenCalledTimes(1);
      const staleFrame = frames.entries().next().value?.[1];
      monitor.stop();
      expect(track.stop).toHaveBeenCalledTimes(1);
      expect(source.disconnect).toHaveBeenCalledTimes(1);
      expect(analyser.disconnect).toHaveBeenCalledTimes(1);
      expect(contexts).toHaveLength(1);
      expect(contexts[0].close).toHaveBeenCalledTimes(1);
      expect(cancelAnimationFrame).toHaveBeenCalled();
      const scheduledBeforeStale = requestAnimationFrame.mock.calls.length;
      staleFrame?.(1300);
      expect(requestAnimationFrame).toHaveBeenCalledTimes(scheduledBeforeStale);
      expect(onSpeechStart).toHaveBeenCalledTimes(1);
    } finally {
      monitor.stop();
    }
  });
});

function frameCount(mock: ReturnType<typeof vi.fn>): number { return mock.mock.calls.length; }

describe("EmbedAvatarPage minimal WebView surface", () => {
  it("reads query parameters safely with the documented defaults and never uses localStorage", () => {
    expect(parseEmbedConfig("")).toEqual({ personaId: "persona-default", baseUrl: "", token: "", bg: "transparent", compact: false });
    expect(parseEmbedConfig("?persona_id=persona-male&base_url=http%3A%2F%2F10.0.2.2%3A8765%2F&bg=dark&compact=1&token=abcdef")).toEqual({
      personaId: "persona-male", baseUrl: "http://10.0.2.2:8765", token: "abcdef", bg: "dark", compact: true,
    });
    expect(parseEmbedConfig("?bg=rainbow&compact=0&base_url=javascript:alert(1)")).toMatchObject({ bg: "transparent", compact: false, baseUrl: "" });
    expect(defaultEmbedIdentity("persona-male")).toMatchObject({ name: "阿澈", avatarAssetId: "builtin-male" });
    expect(defaultEmbedIdentity("persona-default")).toMatchObject({ name: "小影", avatarAssetId: "builtin-default-3d" });
    expect(isEmbedAvatarPath("/embed/avatar")).toBe(true);
    expect(isEmbedAvatarPath("/embed/avatar/extra")).toBe(false);
    expect(isEmbedAvatarPath("/")).toBe(false);
  });

  it("renders a chrome-free portrait stage and hides header/status in compact mode", () => {
    const config = parseEmbedConfig("?persona_id=persona-male&bg=transparent&compact=1");
    const html = renderToStaticMarkup(
      <EmbedAvatarView config={config} command={createEmbedViewState().command} mouthOpen={0} connected />,
    );
    expect(html).toContain("embed-avatar-page bg-transparent is-compact");
    expect(html).not.toContain("embed-avatar-header");
    expect(html).not.toContain("app-sidebar");
    expect(html).not.toContain("app-topbar");
    expect(html).toContain("data-portrait=\"che\"");

    const expanded = renderToStaticMarkup(
      <EmbedAvatarView config={parseEmbedConfig("?persona_id=persona-male&bg=dark")} command={createEmbedViewState().command} mouthOpen={0} connected />,
    );
    expect(expanded).toContain("embed-avatar-page bg-dark");
    expect(expanded).toContain("embed-avatar-header");
    expect(expanded).toContain("阿澈");
    expect(expanded).toContain("已连接");
  });

  it("handles cine-host postMessage avatar.command and mouth.open events safely", () => {
    const initial = createEmbedViewState();
    const next = applyEmbedHostMessage(initial, {
      source: "cine-host", type: "avatar.command",
      payload: { emotion: "amused", intensity: 0.8, gesture: "nod", look_at: "screen", speaking: true },
    });
    expect(next.command).toEqual({ emotion: "amused", intensity: 0.8, gesture: "nod", look_at: "screen", speaking: true });
    expect(next.mouthOpen).toBe(0);
    const mouth = applyEmbedHostMessage(next, { source: "cine-host", type: "mouth.open", payload: { level: 0.65 } });
    expect(mouth.mouthOpen).toBeCloseTo(0.65, 5);
    expect(applyEmbedHostMessage(mouth, { source: "cine-host", type: "mouth.open", payload: { level: 4 } }).mouthOpen).toBe(1);
    expect(applyEmbedHostMessage(mouth, { source: "cine-host", type: "mouth.open", payload: { level: -1 } }).mouthOpen).toBe(0);
    expect(applyEmbedHostMessage(mouth, { source: "evil-host", type: "avatar.command", payload: { emotion: "happy" } })).toBe(mouth);
    expect(applyEmbedHostMessage(mouth, { source: "cine-host", type: "chat.status", payload: {} })).toBe(mouth);
    expect(applyEmbedHostMessage(mouth, null)).toBe(mouth);
    const invalid = applyEmbedHostMessage(mouth, { source: "cine-host", type: "avatar.command", payload: { emotion: "hacker", intensity: "x" } });
    expect(invalid.command.emotion).toBe("amused");
  });

  it("applies avatar.command received over the persona WebSocket and renders thinking state", () => {
    const next = applyEmbedSocketEnvelope(createEmbedViewState(), {
      type: "avatar.command", payload: { emotion: "thinking", intensity: 0.6, gesture: "tilt", look_at: "user", speaking: false },
    });
    expect(next.command).toEqual({ emotion: "thinking", intensity: 0.6, gesture: "tilt", look_at: "user", speaking: false });
    const html = renderToStaticMarkup(
      <EmbedAvatarView config={parseEmbedConfig("")} command={next.command} mouthOpen={0} connected={false} />,
    );
    expect(html).toContain("stage-thinking-frame is-thinking");
    expect(html).toContain("stage-thinking-badge");
  });
});

describe("typed Watch Room API helpers", () => {
  it("builds the authenticated watch room WebSocket URL on the backend room path", () => {
    expect(buildWatchRoomWsUrl("http://127.0.0.1:8765", "watch-1", "abc")).toBe("ws://127.0.0.1:8765/ws/v1/watch/room/watch-1?token=abc");
    expect(buildWatchRoomWsUrl("https://cine.example/base/", "watch id/1", "a b&c")).toBe("wss://cine.example/base/ws/v1/watch/room/watch%20id%2F1?token=a%20b%26c");
    expect(buildWatchRoomWsUrl("https://cine.example", "watch-1", "")).toBe("wss://cine.example/ws/v1/watch/room/watch-1");
  });

  it("calls list, create, get, update and end watch session endpoints with typed payloads", async () => {
    configureClient("", "");
    const originalFetch = globalThis.fetch;
    const requests: Array<{ url: string; method: string; body?: unknown }> = [];
    const watchSession: WatchSession = {
      id: "w1", persona_id: "p1", client_type: "web_local",
      media_ref: { media_key: "local:夜航", media_type: "movie", title: "夜航" },
      status: "active", max_position_ms: 0, duration_watched_ms: 0, proactive_mode: "balanced",
      participants: [], started_at: "2026-01-01T00:00:00Z",
    };
    globalThis.fetch = vi.fn(async (input, init) => {
      requests.push({ url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const url = String(input);
      const data = init?.method === "POST" && url.endsWith("/end")
        ? { session: { ...watchSession, status: "completed" }, diaries: [], bond_updates: [] } satisfies WatchSessionEndResponse
        : url === "/api/v1/watch/sessions" && (init?.method ?? "GET") === "GET"
          ? { sessions: [watchSession] }
          : watchSession;
      return new Response(JSON.stringify(data), { status: 200, headers: { "content-type": "application/json" } });
    }) as unknown as typeof fetch;
    const mediaRef = { media_key: "local:夜航", media_type: "movie" as const, title: "夜航" };
    const createPayload: WatchSessionCreatePayload = { persona_id: "p1", client_type: "web_local", media_ref: mediaRef };
    const endPayload: WatchSessionEndPayload = { status: "completed", user_rating: 8, notes: "记住了窗边的光" };
    try {
      await api.listWatchSessions();
      await api.listWatchSessions({ persona_id: "p1", status: "active", limit: 5 });
      await api.createWatchSession(createPayload);
      await api.getWatchSession("w 1");
      await api.updateWatchSession("w1", { proactive_mode: "chatty", status: "paused", persona_ids: ["p1", "p2"] });
      await api.endWatchSession("w1", endPayload);
      expect(requests).toEqual([
        { url: "/api/v1/watch/sessions", method: "GET", body: undefined },
        { url: "/api/v1/watch/sessions?persona_id=p1&status=active&limit=5", method: "GET", body: undefined },
        { url: "/api/v1/watch/sessions", method: "POST", body: createPayload },
        { url: "/api/v1/watch/sessions/w%201", method: "GET", body: undefined },
        { url: "/api/v1/watch/sessions/w1", method: "PATCH", body: { proactive_mode: "chatty", status: "paused", persona_ids: ["p1", "p2"] } },
        { url: "/api/v1/watch/sessions/w1/end", method: "POST", body: endPayload },
      ]);
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
