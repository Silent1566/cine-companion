import { describe, expect, it, vi } from "vitest";
import { api, buildAuthHeaders, buildAvatarFileUrl, buildWsUrl, configureClient, createWsEnvelope, normalizeModelBaseUrl } from "./client";
import { appendChatDelta, applyAvatarCommand, type ChatMessage } from "../stores/appStore";

describe("client protocol helpers", () => {
  it("normalizes model endpoints without changing custom path prefixes", () => {
    expect(normalizeModelBaseUrl("https://gateway.example:9443")).toBe("https://gateway.example:9443/v1");
    expect(normalizeModelBaseUrl("http://gateway.local:8080/")).toBe("http://gateway.local:8080/v1");
    expect(normalizeModelBaseUrl("https://gateway.example/v1/")).toBe("https://gateway.example/v1");
    expect(normalizeModelBaseUrl("http://gateway.local:8080/v1/chat/completions/")).toBe("http://gateway.local:8080/v1");
    expect(normalizeModelBaseUrl("http://gateway.local:8080/chat/completions")).toBe("http://gateway.local:8080/v1");
    expect(normalizeModelBaseUrl("https://gateway.example/custom/")).toBe("https://gateway.example/custom");
    expect(normalizeModelBaseUrl("https://gateway.example/custom/chat/completions")).toBe("https://gateway.example/custom");
    expect(() => normalizeModelBaseUrl("https://user:pass@gateway.example/v1?key=secret")).toThrow();
    expect(() => normalizeModelBaseUrl("http://@gateway.local:8080/v1")).toThrow();
    expect(() => normalizeModelBaseUrl("http://gateway.local:8080/v1?")).toThrow();
    expect(() => normalizeModelBaseUrl("http://gateway.local:8080/v1#")).toThrow();
    expect(() => normalizeModelBaseUrl("ftp://gateway.local/v1")).toThrow();
  });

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

  it("validates runtime ok===true and non-empty model in api.testChatProvider", async () => {
    configureClient("", "");
    const originalFetch = globalThis.fetch;
    const payload = { slot: "chat" as const, provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "" };
    try {
      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ok: false, model: "qwen2.5", detail: "上游拒绝请求" }), {
        status: 200, headers: { "content-type": "application/json" },
      })) as unknown as typeof fetch;
      await expect(api.testChatProvider(payload)).rejects.toThrow("上游拒绝请求");

      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ok: true, model: "   " }), {
        status: 200, headers: { "content-type": "application/json" },
      })) as unknown as typeof fetch;
      await expect(api.testChatProvider(payload)).rejects.toThrow(/返回异常|model/i);

      globalThis.fetch = vi.fn(async () => new Response("<html>not json</html>", {
        status: 200, headers: { "content-type": "text/html" },
      })) as unknown as typeof fetch;
      await expect(api.testChatProvider(payload)).rejects.toThrow(/返回异常/i);

      globalThis.fetch = vi.fn(async () => new Response(JSON.stringify({ ok: true, model: "qwen2.5" }), {
        status: 200, headers: { "content-type": "application/json" },
      })) as unknown as typeof fetch;
      await expect(api.testChatProvider(payload)).resolves.toEqual({ ok: true, model: "qwen2.5" });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
