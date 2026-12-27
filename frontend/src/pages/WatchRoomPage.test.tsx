import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, type Persona } from "../api/client";
import type { WatchSession, WatchSessionEndResponse } from "../api/watchTypes";
import * as frameDiff from "../watch/frameDiff";
import { WatchRoomController, WatchRoomPage, WatchRoomView, watchRoomWsUrl } from "./WatchRoomPage";

const personas: Persona[] = [
  { id: "ying", name: "小影", tagline: "温柔地陪你看", system_persona: "", speaking_style: "", watch_chattiness: "balanced", user_nickname: "你", avatar_asset_id: "builtin-default-3d", tts_voice: "" },
  { id: "che", name: "阿澈", tagline: "聊聊镜头与故事", system_persona: "", speaking_style: "", watch_chattiness: "quiet", user_nickname: "你", avatar_asset_id: "builtin-male", tts_voice: "" },
  { id: "pet", name: "栗子", tagline: "一起窝在沙发里", system_persona: "", speaking_style: "", watch_chattiness: "chatty", user_nickname: "你", avatar_asset_id: "builtin-pet", tts_voice: "" },
];
const session: WatchSession = {
  id: "watch-1", persona_id: "ying", client_type: "web_local", media_ref: { media_key: "local:夜航", media_type: "movie", title: "夜航" },
  status: "active", max_position_ms: 0, duration_watched_ms: 0, proactive_mode: "balanced", subtitle_count: 3, started_at: "2026-12-23T19:00:00Z",
  participants: personas.slice(0, 2).map((persona, role_order) => ({ persona_id: persona.id, name: persona.name, avatar_asset_id: persona.avatar_asset_id, role_order })),
};
const endResult: WatchSessionEndResponse = {
  session: { ...session, status: "completed" },
  diaries: [{ id: "diary-1", persona_id: "ying", watch_session_id: "watch-1", title: "夜航", watched_date: "2026-12-23", summary: "我们一起记住了窗边那束光。", highlights: ["窗边的长镜头"], user_rating: 8, companion_rating: 9, companion_review: "这段留白很动人。" }],
  bond_updates: [{ persona_id: "ying", stage: "familiar", new_milestones: [{ code: "first_watch", title: "第一次一起看电影", description: "一段新的共同回忆" }] }],
};
const subtitleFile = { name: "夜航.srt", text: async () => "1\n00:09:59,000 --> 00:10:01,000\n眼前的对白\n\n2\n00:10:02,000 --> 00:10:03,000\n尚未发生的秘密\n\n3\n00:10:00,000 --> 00:10:02,001\n持续过长的字幕" } as File;

class FakeWebSocket {
  static OPEN = 1;
  static instances: FakeWebSocket[] = [];
  readyState = 0;
  messages: Array<{ type: string; payload: Record<string, unknown> }> = [];
  onopen: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  constructor(public url: string) { FakeWebSocket.instances.push(this); }
  send(data: string) { this.messages.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.({} as CloseEvent); }
  open() { this.readyState = 1; this.onopen?.({} as Event); }
  receive(type: string, payload: Record<string, unknown>) { this.onmessage?.({ data: JSON.stringify({ type, id: "incoming-1", ts: 1, payload }) } as MessageEvent); }
}

const controllers: WatchRoomController[] = [];
function createRoom() {
  const room = new WatchRoomController({ personas, activePersonaId: "ying", baseUrl: "https://cine.test", token: "room token" });
  controllers.push(room);
  return room;
}
function renderRoom(room: WatchRoomController) { return renderToStaticMarkup(<WatchRoomView controller={room} state={room.getSnapshot()} />); }
async function startRoom() {
  const room = createRoom();
  room.setVideoFile({ name: "夜航.mp4", type: "video/mp4" } as File);
  room.updateSetup({ title: "夜航" });
  room.togglePersona("che");
  await room.setSubtitleFile(subtitleFile);
  await room.startSession();
  const socket = FakeWebSocket.instances.at(-1)!;
  socket.open();
  return { room, socket };
}
function localVideo(positionSeconds = 600) {
  return { currentTime: positionSeconds, duration: 3600, paused: false, ended: false, videoWidth: 1280, videoHeight: 720, readyState: 2, pause: vi.fn(), play: vi.fn().mockResolvedValue(undefined), srcObject: null } as unknown as HTMLVideoElement;
}

beforeEach(() => {
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:watch-video");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(api, "get").mockResolvedValue(personas);
  vi.spyOn(api, "post").mockResolvedValueOnce(session).mockResolvedValueOnce(endResult);
  vi.spyOn(api, "patch").mockResolvedValue({});
});
afterEach(() => {
  for (const room of controllers.splice(0)) room.dispose();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("Watch Room setup and session controls", () => {
  it("renders the Chinese setup and a multi-persona selector with real built-in portraits", () => {
    const html = renderRoom(createRoom());
    expect(renderToStaticMarkup(<WatchRoomPage />)).toContain("陪看影院");
    for (const name of ["小影", "阿澈", "栗子"]) expect(html).toContain(name);
    expect(html).toContain("builtin-portrait-layer is-thumb is-ying");
    expect(html).toContain("builtin-portrait-layer is-thumb is-che");
    expect(html).toContain("builtin-portrait-layer is-thumb is-chestnut");
    expect(html).toContain('type="checkbox"');
    expect(html).toContain('accept="video/*"');
    expect(html).toContain("本地放映室");
    expect(html).toContain("窗口/屏幕陪看");
  });

  it("creates a watch session with both selected personas and opens the isolated room socket", async () => {
    const { room, socket } = await startRoom();
    expect(api.post).toHaveBeenCalledWith("/api/v1/watch/sessions", expect.objectContaining({ persona_id: "ying", persona_ids: ["ying", "che"], client_type: "web_local", proactive_mode: "balanced", subtitles_format: "srt", subtitles_text: expect.stringContaining("尚未发生的秘密") }));
    expect(socket.url).toBe("wss://cine.test/ws/v1/watch/room/watch-1?token=room%20token");
    expect(room.getSnapshot().phase).toBe("watching");
    expect(renderRoom(room)).toContain("结束陪看并生成手账");
    expect(room.getSnapshot().session?.participants).toHaveLength(2);
  });

  it("normalizes same-origin and encoded watch-room websocket URLs", () => {
    vi.stubGlobal("window", { location: { protocol: "https:", host: "watch.test" } });
    expect(watchRoomWsUrl("", "id/with space", "")).toBe("wss://watch.test/ws/v1/watch/room/id%2Fwith%20space");
    expect(watchRoomWsUrl("http://localhost:8765/", "room", "a&b")).toBe("ws://localhost:8765/ws/v1/watch/room/room?token=a%26b");
  });

  it("changes proactive mode immediately on WS and persists it through PATCH", async () => {
    const { room, socket } = await startRoom();
    const pending = room.setProactiveMode("quiet");
    expect(room.getSnapshot().proactiveMode).toBe("quiet");
    expect(socket.messages.at(-1)).toMatchObject({ type: "watch.proactive_mode", payload: { watch_session_id: "watch-1", mode: "quiet" } });
    await pending;
    expect(api.patch).toHaveBeenCalledWith("/api/v1/watch/sessions/watch-1", { proactive_mode: "quiet" });
    await room.setProactiveMode("chatty");
    expect(room.getSnapshot().proactiveMode).toBe("chatty");
  });

  it("rejects missing media and invalid end ratings without losing the room", async () => {
    const empty = createRoom();
    await empty.startSession();
    expect(empty.getSnapshot().error).toContain("视频");
    expect(api.post).not.toHaveBeenCalled();
    const { room } = await startRoom();
    room.updateSetup({ userRating: "11" });
    await room.endSession();
    expect(room.getSnapshot().phase).toBe("watching");
    expect(room.getSnapshot().error).toContain("0–10");
    expect(api.post).toHaveBeenCalledTimes(1);
  });
});

describe("synchronized room chat and companion reactions", () => {
  it("renders incoming danmaku with speaker identity and live thinking status", async () => {
    const { room, socket } = await startRoom();
    socket.receive("chat.status", { turn_id: "turn-1", persona_id: "che", stage: "thinking" });
    socket.receive("danmaku.push", { watch_session_id: "watch-1", persona_id: "che", persona_name: "阿澈", text: "这个镜头真漂亮。", emotion: "touched", playback_ms: 0 });
    const html = renderRoom(room);
    expect(html).toContain("这个镜头真漂亮。");
    expect(html).toContain("在想了");
    expect(html).toContain("watch-danmaku");
    expect(room.getSnapshot().danmaku[0].persona_name).toBe("阿澈");
    room.updateSetup({ danmakuEnabled: false });
    expect(renderRoom(room)).not.toContain('class="watch-danmaku"');
  });

  it("keeps future danmaku hidden and sends only strictly spoiler-safe subtitles when asking one companion", async () => {
    const { room, socket } = await startRoom();
    room.attachVideo(localVideo());
    room.syncPlayback(true);
    socket.receive("danmaku.push", { watch_session_id: "watch-1", persona_id: "che", text: "未来的台词", emotion: "neutral", playback_ms: 602000 });
    socket.receive("danmaku.push", { watch_session_id: "another-room", text: "其他房间", emotion: "neutral", playback_ms: 0 });
    expect(renderRoom(room)).not.toContain("未来的台词");
    expect(renderRoom(room)).not.toContain("其他房间");
    room.updateSetup({ draftChat: "这束光有什么含义？", targetPersonaId: "che" });
    room.sendChat();
    const chat = socket.messages.find(message => message.type === "chat.send")!;
    expect(chat.payload).toMatchObject({ text: "这束光有什么含义？", watch_session_id: "watch-1", target_persona_id: "che", episode_progress: { position_ms: 600000 } });
    expect(chat.payload).not.toHaveProperty("persona_id");
    const windows = socket.messages.filter(message => message.type === "watch.subtitle_window");
    expect(windows.at(-1)?.payload.cues).toEqual([{ start_ms: 599000, end_ms: 601000, text: "眼前的对白" }]);
    expect(room.getSnapshot().draftChat).toBe("");
  });

  it("applies a suggested pause and rewind only after the user chooses the action", async () => {
    const { room, socket } = await startRoom();
    const video = localVideo();
    room.attachVideo(video);
    socket.receive("watch.control_suggestion", { watch_session_id: "watch-1", persona_id: "ying", action: "pause", reason: "这里值得停下来聊聊。" });
    expect(video.pause).not.toHaveBeenCalled();
    expect(renderRoom(room)).toContain("暂停影片");
    expect(renderRoom(room)).toContain("这里值得停下来聊聊。");
    room.applyControlSuggestion();
    expect(video.pause).toHaveBeenCalledTimes(1);
    expect(room.getSnapshot().suggestion).toBeNull();
    socket.receive("watch.control_suggestion", { watch_session_id: "watch-1", action: "seek_relative", delta_ms: -8000, reason: "再看一眼这个细节。" });
    room.applyControlSuggestion();
    expect(video.currentTime).toBe(592);
    expect(room.getSnapshot().positionMs).toBe(592000);
  });

  it("streams separate companion replies and keeps an unsent draft after disconnect", async () => {
    const { room, socket } = await startRoom();
    socket.receive("chat.delta", { turn_id: "t1", persona_id: "che", delta: "我觉得" });
    socket.receive("chat.done", { turn_id: "t1", persona_id: "che", full_text: "我觉得是希望。", emotion: "touched" });
    socket.receive("avatar.command", { persona_id: "che", emotion: "touched", speaking: true });
    expect(renderRoom(room)).toContain("我觉得是希望。");
    expect(renderRoom(room)).toContain("正在说话");
    socket.close();
    room.updateSetup({ draftChat: "等连接恢复再聊" });
    room.sendChat();
    expect(room.getSnapshot().draftChat).toBe("等连接恢复再聊");
    expect(room.getSnapshot().error).toContain("连接");
  });
});

describe("watch room resource races", () => {
  it("freezes media and participants while session creation is pending", async () => {
    let resolve!: (value: WatchSession) => void;
    const pending = new Promise<WatchSession>(done => { resolve = done; });
    vi.mocked(api.post).mockReset().mockReturnValueOnce(pending);
    const room = createRoom();
    room.setVideoFile({ name: "夜航.mp4", type: "video/mp4" } as File);
    room.updateSetup({ title: "夜航" });
    const start = room.startSession();
    room.updateSetup({ mode: "capture", title: "另一部影片" });
    room.togglePersona("che");
    room.setVideoFile({ name: "另一部.mp4", type: "video/mp4" } as File);
    expect(room.getSnapshot()).toMatchObject({ mode: "local", title: "夜航", videoName: "夜航.mp4", selectedPersonaIds: ["ying"] });
    resolve(session);
    await start;
    expect(room.getSnapshot().phase).toBe("watching");
  });

  it("deduplicates display requests and stops streams that arrive after cancellation", async () => {
    let resolve!: (value: MediaStream) => void;
    const pending = new Promise<MediaStream>(done => { resolve = done; });
    const stop = vi.fn();
    const track = { stop, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    const stream = { getTracks: () => [track], getVideoTracks: () => [track] } as unknown as MediaStream;
    const getDisplayMedia = vi.fn().mockReturnValue(pending);
    vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia } });
    const room = createRoom();
    room.updateSetup({ mode: "capture" });
    const first = room.startCapture();
    const duplicate = room.startCapture();
    room.stopCapture();
    resolve(stream);
    await Promise.all([first, duplicate]);
    expect(getDisplayMedia).toHaveBeenCalledTimes(1);
    expect(stop).toHaveBeenCalledTimes(1);
    expect(room.getSnapshot().captureActive).toBe(false);
  });

  it("ends local movies automatically but leaves a terminated display preview in its room", async () => {
    const { room } = await startRoom();
    await room.handleVideoEnded();
    expect(room.getSnapshot().phase).toBe("ended");
    vi.mocked(api.post).mockReset().mockResolvedValueOnce({ ...session, client_type: "web_capture" });
    const track = { stop: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn() };
    vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia: vi.fn().mockResolvedValue({ getTracks: () => [track], getVideoTracks: () => [track] }) } });
    const capture = createRoom();
    capture.updateSetup({ mode: "capture" });
    await capture.startCapture();
    await capture.startSession();
    await capture.handleVideoEnded();
    expect(capture.getSnapshot().phase).toBe("watching");
    expect(api.post).toHaveBeenCalledTimes(1);
  });
});


describe("keyframe vision feedback", () => {
  beforeEach(() => {
    vi.spyOn(frameDiff, "captureVideoKeyframe").mockReturnValue({
      grid: new Uint8Array(64), frameHash: "frame", diffScore: 0.8, imageBase64: "ZmFrZQ==",
    });
  });

  it("shows sent, not read, until feedback arrives and never queues frames or attaches them to chat", async () => {
    const { room, socket } = await startRoom();
    const video = localVideo();
    room.attachVideo(video);
    room.captureFrame("user_ask");
    const pending = renderRoom(room);
    expect(pending).toContain("已发送 1 帧");
    expect(pending).toContain("等待识别结果");
    expect(pending.split("</button>").find(part => part.includes("看一眼当前画面"))).toContain('disabled=""');
    expect(pending).not.toContain("已返回画面描述");
    room.captureFrame("user_ask");
    room.captureFrame();
    room.updateSetup({ draftChat: "聊聊刚才的字幕" });
    room.sendChat();
    expect(socket.messages.filter(message => message.type === "watch.keyframe")).toHaveLength(1);
    expect(socket.messages.at(-1)?.type).toBe("chat.send");
    const result = { watch_session_id: "watch-1", status: "ready", position_ms: 600000, duration_ms: 123 };
    for (const invalid of [{ watch_session_id: "other" }, { status: "unknown" }, { position_ms: 599000 }, { duration_ms: -1 }]) {
      socket.receive("watch.vision", { ...result, ...invalid });
    }
    expect(renderRoom(room)).toContain("等待识别结果");
    socket.receive("watch.vision", result);
    const ready = renderRoom(room);
    expect(ready).toContain("已返回画面描述");
    expect(ready).toContain("硬字幕可能漏读");
    expect(ready).toContain("123 ms");
    video.currentTime = 590;
    room.captureFrame("user_ask");
    socket.receive("watch.vision", result);
    expect(renderRoom(room)).toContain("等待识别结果");
    socket.receive("watch.vision", { ...result, position_ms: 590000, status: "failed" });
    socket.receive("watch.vision", result);
    expect(renderRoom(room)).toContain("识别失败");
  });

  it.each([
    ["unavailable", "未配置视觉模型"], ["timeout", "识别超时"], ["failed", "检查模型是否支持图片"],
    ["empty", "未返回画面描述"], ["duplicate", "未重复识别"],
  ])("renders %s without exposing raw provider text", async (status, hint) => {
    const { room, socket } = await startRoom();
    room.attachVideo(localVideo());
    room.captureFrame("user_ask");
    socket.receive("watch.vision", { watch_session_id: "watch-1", position_ms: 600000, status, duration_ms: 0, error: "private error" });
    const html = renderRoom(room);
    expect(html).toContain(hint);
    expect(html).not.toContain("private error");
    expect(html).not.toContain("等待识别结果");
  });

  it("pauses automatic window uploads while waiting or unconfigured and permits a manual retry", async () => {
    vi.useFakeTimers();
    const track = { stop: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn() };
    vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia: vi.fn().mockResolvedValue({ getTracks: () => [track], getVideoTracks: () => [track] }) } });
    const room = createRoom();
    room.updateSetup({ mode: "capture", captureProgress: "10:00" });
    await room.startSession();
    const socket = FakeWebSocket.instances.at(-1)!;
    socket.open();
    room.attachVideo(localVideo());
    const frames = () => socket.messages.filter(message => message.type === "watch.keyframe");
    vi.advanceTimersByTime(6000);
    expect(frames()).toHaveLength(1);
    socket.receive("watch.vision", { watch_session_id: "watch-1", position_ms: frames()[0].payload.position_ms, status: "unavailable", duration_ms: 12 });
    vi.advanceTimersByTime(6000);
    expect(renderRoom(room)).toContain('<small role="status">10:00 · 未配置视觉模型');
    expect(frames()).toHaveLength(1);
    room.captureFrame("user_ask");
    expect(frames()).toHaveLength(2);
  });

  it("releases a pending capture on legacy servers without inventing a recognition outcome", async () => {
    vi.useFakeTimers();
    const { room, socket } = await startRoom();
    room.attachVideo(localVideo());
    room.captureFrame("user_ask");
    vi.advanceTimersByTime(21000);
    expect(renderRoom(room)).toContain("未收到识别反馈");
    room.captureFrame("user_ask");
    expect(socket.messages.filter(message => message.type === "watch.keyframe")).toHaveLength(2);
  });
});

describe("screen capture and watch diary", () => {
  it("requests a video-only display stream, aligns external progress and releases tracks on cleanup", async () => {
    const stop = vi.fn();
    const track = { stop, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    const stream = { getTracks: () => [track], getVideoTracks: () => [track] } as unknown as MediaStream;
    const getDisplayMedia = vi.fn().mockResolvedValue(stream);
    vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia } });
    const room = createRoom();
    room.updateSetup({ mode: "capture", captureProgress: "10:00" });
    await room.startCapture();
    expect(getDisplayMedia).toHaveBeenCalledWith({ video: true, audio: false });
    await room.startSession();
    expect(room.getSnapshot().positionMs).toBe(600000);
    room.dispose();
    expect(stop).toHaveBeenCalledTimes(1);
    expect(room.getSnapshot().captureActive).toBe(false);
  });

  it("generates editable diaries and renders unlocked bond milestones when the watch ends", async () => {
    const { room, socket } = await startRoom();
    room.updateSetup({ userRating: "8", notes: "喜欢结尾的留白。" });
    await room.endSession();
    expect(api.post).toHaveBeenLastCalledWith("/api/v1/watch/sessions/watch-1/end", expect.objectContaining({ status: "completed", user_rating: 8, notes: "喜欢结尾的留白。" }));
    expect(room.getSnapshot().phase).toBe("ended");
    expect(socket.readyState).toBe(3);
    const html = renderRoom(room);
    expect(html).toContain("我们一起记住了窗边那束光。");
    expect(html).toContain("第一次一起看电影");
    room.updateDiary("diary-1", { summary: "改写后的共同回忆。" });
    await room.saveDiary("diary-1");
    expect(api.patch).toHaveBeenLastCalledWith("/api/v1/diaries/diary-1", expect.objectContaining({ summary: "改写后的共同回忆。", highlights: ["窗边的长镜头"] }));
    expect(renderRoom(room)).toContain("改写后的共同回忆。");
    expect(room.getSnapshot().savedDiaryIds).toContain("diary-1");
  });

  it("can jump the shared-window clock within bounds and discard old vision feedback", async () => {
    vi.useFakeTimers();
    vi.spyOn(frameDiff, "captureVideoKeyframe").mockReturnValue({
      grid: new Uint8Array(64), frameHash: "seek", diffScore: 1, imageBase64: "ZmFrZQ==",
    });
    const room = createRoom();
    const track = { stop: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn() };
    vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia: vi.fn().mockResolvedValue({ getTracks: () => [track], getVideoTracks: () => [track] }) } });
    room.updateSetup({ mode: "capture", captureProgress: "10:00" });
    await room.startCapture();
    await room.startSession();
    const socket = FakeWebSocket.instances.at(-1)!;
    socket.open();
    room.attachVideo(localVideo());
    room.captureFrame("user_ask");
    const stale = room.getSnapshot().vision;
    expect(stale?.status).toBe("waiting");
    room.setCapturePlaying(false);
    vi.advanceTimersByTime(2000);
    expect(room.getSnapshot().positionMs).toBe(600_000);
    room.seekCapture(-15_000);
    expect(room.getSnapshot().positionMs).toBe(585_000);
    expect(room.getSnapshot().vision).toBeNull();
    expect(room.getSnapshot().suggestion).toBeNull();
    socket.receive("watch.vision", { watch_session_id: "watch-1", position_ms: stale?.positionMs, status: "ready", duration_ms: 1 });
    expect(room.getSnapshot().vision).toBeNull();
    room.seekCapture(-600_000);
    expect(room.getSnapshot().positionMs).toBe(0);
    expect(room.getSnapshot().captureProgress).toBe("00:00");
    const seek = socket.messages.filter(message => message.type === "watch.state").at(-1);
    expect(seek?.payload).toMatchObject({ position_ms: 0, timeline_revision: expect.any(Number) });
    room.updateSetup({ captureProgress: "0:60" });
    room.alignCaptureProgress();
    expect(room.getSnapshot().error).toBeTruthy();
    expect(room.getSnapshot().positionMs).toBe(0);
    room.updateSetup({ captureProgress: "10:00" });
    room.alignCaptureProgress();
    room.captureFrame("user_ask");
    const feedback = { watch_session_id: "watch-1", position_ms: 600_000, status: "ready", duration_ms: 5, subtitle_source: "hard", has_description: true };
    socket.receive("watch.vision", { ...feedback, timeline_revision: 0 });
    expect(room.getSnapshot().vision?.status).toBe("waiting");
    socket.receive("watch.vision", { ...feedback, timeline_revision: socket.messages.at(-1)?.payload.timeline_revision });
    expect(renderRoom(room)).toContain("已读到硬字幕");
    room.setCapturePlaying(true);
    vi.advanceTimersByTime(1000);
    expect(room.getSnapshot().positionMs).toBe(601_000);
    expect(room.getSnapshot().durationWatchedMs).toBe(1000);
  });

  it("labels imported captions as authoritative and reports no-cue windows honestly", async () => {
    const { room } = await startRoom();
    room.attachVideo(localVideo());
    room.syncPlayback(true);
    expect(renderRoom(room)).toContain("导入字幕");
    room.attachVideo(localVideo(700));
    room.syncPlayback(true);
    expect(renderRoom(room)).toContain("暂无字幕");
  });
});
