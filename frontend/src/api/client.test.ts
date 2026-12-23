import { describe, expect, it } from "vitest";
import { buildAuthHeaders, buildAvatarFileUrl, buildWsUrl, createWsEnvelope } from "./client";
import { appendChatDelta, applyAvatarCommand, type ChatMessage } from "../stores/appStore";

describe("client protocol helpers", () => {
  it("attaches bearer token for REST and query token for WS", () => {
    expect(buildAuthHeaders("abc")).toEqual({ Authorization: "Bearer abc" });
    expect(buildAuthHeaders("")).toEqual({});
    expect(buildWsUrl("http://127.0.0.1:8765", "p1", "abc")).toBe(
      "ws://127.0.0.1:8765/ws/v1/session/p1?token=abc"
    );
  });

  it("uses secure websocket for https and omits an empty token", () => {
    expect(buildWsUrl("https://cine.example/base/", "persona-2", "")).toBe(
      "wss://cine.example/base/ws/v1/session/persona-2"
    );
  });

  it("encodes websocket persona ids and tokens", () => {
    expect(buildWsUrl("http://localhost:8765", "persona one", "a b&c")).toBe(
      "ws://localhost:8765/ws/v1/session/persona%20one?token=a%20b%26c"
    );
  });

  it("builds authenticated avatar file URLs with encoded path segments", () => {
    expect(buildAvatarFileUrl("https://cine.example/", "avatar one", "model/model 1.model3.json", "a b&c")).toBe(
      "https://cine.example/api/v1/avatars/avatar%20one/files/model/model%201.model3.json?token=a%20b%26c"
    );
    expect(buildAvatarFileUrl("/", "asset", "textures/body.png")).toBe(
      "/api/v1/avatars/asset/files/textures/body.png"
    );
  });

  it("creates the backend WebSocket envelope shape", () => {
    expect(createWsEnvelope("chat.send", { text: "晚上好" }, "turn-1", 42)).toEqual({
      type: "chat.send",
      id: "turn-1",
      ts: 42,
      payload: { text: "晚上好" },
    });
  });

  it("merges streamed deltas into their assistant turn", () => {
    const messages: ChatMessage[] = [{ id: "turn-1", role: "assistant", content: "你" }];
    expect(appendChatDelta(messages, "turn-1", "好。")).toEqual([
      { id: "turn-1", role: "assistant", content: "你好。" },
    ]);
  });

  it("clamps avatar intensity while preserving the command", () => {
    expect(applyAvatarCommand({
      emotion: "amused", intensity: 1.8, gesture: "nod", look_at: "screen", speaking: true,
    })).toEqual({
      emotion: "amused", intensity: 1, gesture: "nod", look_at: "screen", speaking: true,
    });
  });
});
