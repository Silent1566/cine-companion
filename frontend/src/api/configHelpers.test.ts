import { describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  applyChatDraftChange,
  areChatPayloadsEqual,
  buildChatSlotPayload,
  canSubmitChatActions,
  describeAvatarAsset,
  isCineCompanionHealth,
  isPayloadMatchingSavedConfig,
  matchesSavedVerification,
  normalizeServiceBaseUrl,
  verifyCineCompanionService,
} from "./configHelpers";
import { api, configureClient } from "./client";
import { SETTINGS_STORAGE_KEY, useAppStore } from "../stores/appStore";
import { SettingsPage } from "../pages/SettingsPage";

const validHealth = {
  version: "0.1.0",
  status: "ok",
  auth_required: false,
  capabilities: { sqlite: true, fts5: true, tts_ready: true, chat_configured: false },
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("chat model slot payload & key semantics", () => {
  it("normalizes endpoint and omits api_key on same normalized target to keep saved key", () => {
    const payload = buildChatSlotPayload(
      {
        provider: "openai",
        base_url: "http://gateway.local:8080/v1/chat/completions/",
        model: "qwen2.5",
        api_key: "   ",
        clear_api_key: false,
      },
      { base_url: "http://gateway.local:8080", has_api_key: true }
    );
    expect(payload).toEqual({
      slot: "chat",
      provider: "openai",
      base_url: "http://gateway.local:8080/v1",
      model: "qwen2.5",
    });
    expect("api_key" in payload).toBe(false);
  });

  it("sends explicit empty api_key when user clears key on same target", () => {
    const payload = buildChatSlotPayload(
      {
        provider: "openai",
        base_url: "http://gateway.local:8080/v1",
        model: "qwen2.5",
        api_key: "",
        clear_api_key: true,
      },
      { base_url: "http://gateway.local:8080/v1", has_api_key: true }
    );
    expect(payload.api_key).toBe("");
  });

  it("rejects test/save when destination URL changes while a key is already saved unless re-entered or cleared", () => {
    expect(() =>
      buildChatSlotPayload(
        {
          provider: "openai",
          base_url: "http://other-gateway.local:9000",
          model: "qwen2.5",
          api_key: "",
          clear_api_key: false,
        },
        { base_url: "http://gateway.local:8080/v1", has_api_key: true }
      )
    ).toThrow(/更换|密钥/);
  });

  it("allows destination URL change when user enters a new key or explicitly selects no key", () => {
    const withNewKey = buildChatSlotPayload(
      {
        provider: "openai",
        base_url: "http://other-gateway.local:9000/custom/",
        model: "llama3",
        api_key: "new-gateway-key",
        clear_api_key: false,
      },
      { base_url: "http://gateway.local:8080/v1", has_api_key: true }
    );
    expect(withNewKey).toEqual({
      slot: "chat",
      provider: "openai",
      base_url: "http://other-gateway.local:9000/custom",
      model: "llama3",
      api_key: "new-gateway-key",
    });

    const withNoKey = buildChatSlotPayload(
      {
        provider: "openai",
        base_url: "http://other-gateway.local:9000",
        model: "llama3",
        api_key: "",
        clear_api_key: true,
      },
      { base_url: "http://gateway.local:8080/v1", has_api_key: true }
    );
    expect(withNoKey.api_key).toBe("");
  });

  it("sends explicit empty api_key when no key was previously saved and input is blank", () => {
    const payload = buildChatSlotPayload(
      {
        provider: "",
        base_url: "http://gateway.local:8080",
        model: "qwen2.5",
        api_key: "",
        clear_api_key: false,
      },
      { base_url: "", has_api_key: false }
    );
    expect(payload).toEqual({
      slot: "chat",
      provider: "openai",
      base_url: "http://gateway.local:8080/v1",
      model: "qwen2.5",
      api_key: "",
    });
  });

  it("requires non-empty model id", () => {
    expect(() =>
      buildChatSlotPayload(
        { provider: "openai", base_url: "http://gateway.local:8080", model: "  ", api_key: "", clear_api_key: false },
        { base_url: "", has_api_key: false }
      )
    ).toThrow(/模型/);
  });
});

describe("CineCompanion service verification & isolation", () => {
  it("normalizes same-origin and custom service URLs while rejecting unsafe URLs", () => {
    expect(normalizeServiceBaseUrl("   ")).toBe("");
    expect(normalizeServiceBaseUrl("http://127.0.0.1:8765///")).toBe("http://127.0.0.1:8765");
    expect(() => normalizeServiceBaseUrl("http://user:pass@127.0.0.1:8765")).toThrow();
    expect(() => normalizeServiceBaseUrl("http://127.0.0.1:8765?token=1")).toThrow();
    expect(() => normalizeServiceBaseUrl("http://127.0.0.1:8765#hash")).toThrow();
  });

  it("identifies genuine CineCompanion health payloads and rejects foreign endpoints", () => {
    expect(isCineCompanionHealth(validHealth)).toBe(true);
    expect(isCineCompanionHealth({ status: "ok" })).toBe(false);
    expect(isCineCompanionHealth({ object: "list", data: [] })).toBe(false);
    expect(isCineCompanionHealth(null)).toBe(false);
  });

  it("probes /api/v1/health anonymously before calling /api/v1/auth/check on same-origin", async () => {
    const calls: Array<{ url: string; auth: string | null }> = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      calls.push({ url, auth: headers.get("Authorization") });
      if (url === "/api/v1/health") return jsonResponse({ ...validHealth, auth_required: true });
      if (url === "/api/v1/auth/check") return jsonResponse({ ok: true });
      return jsonResponse({}, 404);
    });

    const result = await verifyCineCompanionService({
      draftBaseUrl: "",
      draftToken: "service-secret-token",
      currentBaseUrl: "",
      currentToken: "service-secret-token",
      tokenChanged: false,
      fetchImpl: mockFetch as unknown as typeof fetch,
    });

    expect(result.baseUrl).toBe("");
    expect(result.token).toBe("service-secret-token");
    expect(calls).toEqual([
      { url: "/api/v1/health", auth: null },
      { url: "/api/v1/auth/check", auth: "Bearer service-secret-token" },
    ]);
  });

  it("never forwards old service token when switching to a different service URL", async () => {
    const calls: Array<{ url: string; auth: string | null }> = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      calls.push({ url, auth: headers.get("Authorization") });
      if (url === "http://other-cine.local:8765/api/v1/health") {
        return jsonResponse({ ...validHealth, auth_required: true });
      }
      return jsonResponse({ ok: true });
    });

    await expect(
      verifyCineCompanionService({
        draftBaseUrl: "http://other-cine.local:8765",
        draftToken: "old-service-token",
        currentBaseUrl: "",
        currentToken: "old-service-token",
        tokenChanged: false,
        fetchImpl: mockFetch as unknown as typeof fetch,
      })
    ).rejects.toThrow(/不会自动|Token/);

    expect(calls).toEqual([
      { url: "http://other-cine.local:8765/api/v1/health", auth: null },
    ]);
  });

  it("never sends auth token to a non-CineCompanion server and preserves active store state on failure", async () => {
    useAppStore.getState().setApiSettings("", "active-cine-token");
    useAppStore.getState().setAuthenticated(true);

    const calls: string[] = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      calls.push(url);
      if (url.includes("model-gateway.local")) {
        throw new TypeError("Failed to fetch");
      }
      return jsonResponse({ detail: "not found" }, 404);
    });

    await expect(
      verifyCineCompanionService({
        draftBaseUrl: "http://model-gateway.local:3430",
        draftToken: "some-key",
        currentBaseUrl: "",
        currentToken: "active-cine-token",
        tokenChanged: true,
        fetchImpl: mockFetch as unknown as typeof fetch,
      })
    ).rejects.toThrow(/对话模型/);

    expect(calls).toEqual(["http://model-gateway.local:3430/api/v1/health"]);
    expect(useAppStore.getState().baseUrl).toBe("");
    expect(useAppStore.getState().token).toBe("active-cine-token");
    expect(useAppStore.getState().authenticated).toBe(true);
  });

  it("distinguishes 401 service token error from model API key", async () => {
    const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health")) return jsonResponse({ ...validHealth, auth_required: true });
      return jsonResponse({ detail: "Invalid token" }, 401);
    });

    await expect(
      verifyCineCompanionService({
        draftBaseUrl: "",
        draftToken: "wrong-token",
        currentBaseUrl: "",
        tokenChanged: true,
        fetchImpl: mockFetch as unknown as typeof fetch,
      })
    ).rejects.toThrow(/影伴.*Token|API Key/);
  });

  it("keeps model API key separate from service Bearer token during chat test request", async () => {
    configureClient("", "cine-service-token");
    const originalFetch = globalThis.fetch;
    const captured: Array<{ url: string; auth: string | null; body: string }> = [];
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      captured.push({ url: String(input), auth: headers.get("Authorization"), body: String(init?.body ?? "") });
      return jsonResponse({ ok: true, model: "gpt-4o-mini" });
    }) as unknown as typeof fetch;

    try {
      const result = await api.testChatProvider({
        slot: "chat",
        provider: "openai",
        base_url: "http://gateway.local:8080/v1",
        model: "gpt-4o-mini",
        api_key: "model-only-key",
      });
      expect(result).toEqual({ ok: true, model: "gpt-4o-mini" });
      expect(captured).toHaveLength(1);
      expect(captured[0].url).toBe("/api/v1/config/providers/chat/test");
      expect(captured[0].auth).toBe("Bearer cine-service-token");
      expect(captured[0].url).not.toContain("model-only-key");
      expect(JSON.parse(captured[0].body)).toEqual({
        slot: "chat",
        provider: "openai",
        base_url: "http://gateway.local:8080/v1",
        model: "gpt-4o-mini",
        api_key: "model-only-key",
      });
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});

describe("built-in avatar metadata", () => {
  it("labels built-in female, male, and pet avatars clearly", () => {
    expect(describeAvatarAsset({ id: "builtin-default-3d", name: "小影·程序化形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} }).badge).toContain("内置");
    expect(describeAvatarAsset({ id: "builtin-male", name: "阿澈·程序化形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} }).subtitle).toContain("男");
    expect(describeAvatarAsset({ id: "builtin-pet", name: "栗子·程序化形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} }).subtitle).toContain("萌宠");
  });
});

describe("storage isolation & same-origin restore", () => {
  it("persists only CineCompanion baseUrl and token in localStorage, never model keys, and resets verified model on host switch", () => {
    const storage = new Map<string, string>();
    const prevStorage = globalThis.localStorage;
    Object.defineProperty(globalThis, "localStorage", {
      configurable: true,
      value: {
        getItem: (k: string) => storage.get(k) ?? null,
        setItem: (k: string, v: string) => { storage.set(k, v); },
        removeItem: (k: string) => { storage.delete(k); },
      },
    });
    try {
      useAppStore.getState().setApiSettings("http://127.0.0.1:8765/", "cine-token");
      useAppStore.getState().setChatModelVerified({
        serviceBaseUrl: "http://127.0.0.1:8765",
        provider: "openai",
        model: "gpt-4o-mini",
        baseUrl: "http://gw.local:8080/v1",
        hasApiKey: true,
        apiKeyMasked: "sk-***1234",
      });
      const raw = storage.get(SETTINGS_STORAGE_KEY);
      expect(raw).toBe(JSON.stringify({ baseUrl: "http://127.0.0.1:8765", token: "cine-token" }));
      expect(raw).not.toContain("api_key");

      // Switching back to same-origin clears stale model verification
      useAppStore.getState().setApiSettings("", "");
      expect(useAppStore.getState().baseUrl).toBe("");
      expect(useAppStore.getState().chatModelVerified).toBeNull();
    } finally {
      Object.defineProperty(globalThis, "localStorage", { configurable: true, value: prevStorage });
    }
  });

  it("restores same-origin cleanly without forwarding a remote service token", async () => {
    const calls: Array<{ url: string; auth: string | null }> = [];
    const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      calls.push({ url, auth: headers.get("Authorization") });
      if (url === "/api/v1/health") return jsonResponse(validHealth);
      if (url === "/api/v1/auth/check") return jsonResponse({ ok: true });
      return jsonResponse({}, 404);
    });

    const result = await verifyCineCompanionService({
      draftBaseUrl: "",
      draftToken: "remote-only-token",
      currentBaseUrl: "http://remote-cine.local:8765",
      currentToken: "remote-only-token",
      tokenChanged: false,
      fetchImpl: mockFetch as unknown as typeof fetch,
    });

    expect(result.baseUrl).toBe("");
    expect(result.token).toBe("");
    expect(calls).toEqual([
      { url: "/api/v1/health", auth: null },
      { url: "/api/v1/auth/check", auth: null },
    ]);
  });
});

describe("SettingsPage structure & separation", () => {
  it("prioritizes the dedicated chat model card, separates CineCompanion service, avoids duplicate chat slots, and avoids hardcoded user IPs", () => {
    useAppStore.getState().setApiSettings("", "");
    const html = renderToStaticMarkup(createElement(SettingsPage));
    const chatIdx = html.indexOf('id="chat-model-heading"');
    const serviceIdx = html.indexOf('id="service-gate-heading"');
    const otherIdx = html.indexOf('id="other-slots-heading"');

    expect(chatIdx).toBeGreaterThan(-1);
    expect(serviceIdx).toBeGreaterThan(chatIdx);
    expect(otherIdx).toBeGreaterThan(serviceIdx);
    expect(html).toContain("非模型地址");
    expect(html).toContain("恢复同源");
    expect(html).toContain("测试连接");
    expect(html).toContain("保存对话模型");
    expect(html).toContain("此地址无需密钥");
    expect(html).toContain("极短无隐私");
    // Other slots table must NOT include a duplicate chat row
    const tableSlice = html.slice(otherIdx);
    expect(tableSlice).toContain("视觉");
    expect(tableSlice).toContain("语音合成");
    expect(tableSlice).not.toContain("<span class=\"slot-dot\"></span>对话");
    // Never hardcode private LAN user IP
    expect(html).not.toMatch(/\b192\.168\.\d+\.\d+\b/);
    // Never recommend non-OpenAI native protocols in the OpenAI-compatible chat form
    expect(html).not.toContain('value="anthropic"');
    expect(html).not.toContain('value="gemini"');
    expect(html).not.toContain('value="ollama"');
  });
});

describe("verified state integrity, draft key isolation, and service switch gating", () => {
  it("treats testing a new key on the same URL as draft-only, not saved-config verification", () => {
    const saved = {
      provider: "openai",
      base_url: "http://gw.local:8080/v1",
      model: "qwen2.5",
      has_api_key: true,
      api_key_masked: "sk-***old",
      configured: true,
    };
    const draftWithNewKey = buildChatSlotPayload(
      { provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "new-key", clear_api_key: false },
      saved
    );
    expect(isPayloadMatchingSavedConfig(draftWithNewKey, saved)).toBe(false);

    const draftKeepingSavedKey = buildChatSlotPayload(
      { provider: "openai", base_url: "http://gw.local:8080", model: "qwen2.5", api_key: "", clear_api_key: false },
      saved
    );
    expect(isPayloadMatchingSavedConfig(draftKeepingSavedKey, saved)).toBe(true);
  });

  it("rejects inheriting verification when key changes between test and save", () => {
    const tested = { slot: "chat" as const, provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-a" };
    const savedDifferentKey = { slot: "chat" as const, provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-b" };
    const savedSameKey = { slot: "chat" as const, provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-a" };
    const savedOmittedKey = { slot: "chat" as const, provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5" };

    expect(areChatPayloadsEqual(tested, savedDifferentKey)).toBe(false);
    expect(areChatPayloadsEqual(tested, savedOmittedKey)).toBe(false);
    expect(areChatPayloadsEqual(tested, savedSameKey)).toBe(true);
  });

  it("restores saved verification only when service, provider, URL, model, and masked key snapshot all match", () => {
    const verified = {
      serviceBaseUrl: "",
      provider: "openai",
      baseUrl: "http://gw.local:8080/v1",
      model: "qwen2.5",
      hasApiKey: true,
      apiKeyMasked: "sk-***aaaa",
    };
    const matchingSaved = {
      provider: "openai",
      base_url: "http://gw.local:8080/v1",
      model: "qwen2.5",
      has_api_key: true,
      api_key_masked: "sk-***aaaa",
      configured: true,
    };
    expect(matchesSavedVerification(verified, matchingSaved, "")).toBe(true);
    // Different masked key (rotated key saved elsewhere or without re-testing)
    expect(matchesSavedVerification(verified, { ...matchingSaved, api_key_masked: "sk-***bbbb" }, "")).toBe(false);
    // Key cleared without re-testing
    expect(matchesSavedVerification(verified, { ...matchingSaved, has_api_key: false, api_key_masked: "" }, "")).toBe(false);
    // Different CineCompanion service host
    expect(matchesSavedVerification(verified, matchingSaved, "http://other-cine.local:8765")).toBe(false);
  });

  it("clears a draft API key automatically when changing the model gateway destination URL", () => {
    const initial = {
      draft: { provider: "openai", base_url: "http://gw-a.local:8080/v1", model: "qwen2.5", api_key: "key-for-a", clear_api_key: false },
      keyBoundBaseUrl: "http://gw-a.local:8080/v1",
    };
    // Equivalent normalized URL keeps the draft key
    const sameTarget = applyChatDraftChange(initial, { base_url: "http://gw-a.local:8080/" });
    expect(sameTarget.draft.api_key).toBe("key-for-a");
    expect(sameTarget.clearedDraftKey).toBe(false);

    // Different destination clears the draft key so it is never sent to another gateway
    const differentTarget = applyChatDraftChange(initial, { base_url: "http://gw-b.local:9000/v1" });
    expect(differentTarget.draft.api_key).toBe("");
    expect(differentTarget.keyBoundBaseUrl).toBe("");
    expect(differentTarget.clearedDraftKey).toBe(true);
  });

  it("blocks chat test/save actions while service config is switching or still loading", () => {
    expect(canSubmitChatActions({ serviceStatus: "connected", configLoaded: false, serviceBusy: false, chatBusy: false })).toBe(false);
    expect(canSubmitChatActions({ serviceStatus: "connected", configLoaded: true, serviceBusy: true, chatBusy: false })).toBe(false);
    expect(canSubmitChatActions({ serviceStatus: "connected", configLoaded: true, serviceBusy: false, chatBusy: true })).toBe(false);
    expect(canSubmitChatActions({ serviceStatus: "disconnected", configLoaded: true, serviceBusy: false, chatBusy: false })).toBe(false);
    expect(canSubmitChatActions({ serviceStatus: "connected", configLoaded: true, serviceBusy: false, chatBusy: false })).toBe(true);
  });

  it("simulates leave-and-return lifecycle: unsaved new-key test never verifies saved config, and unverified save clears old verification", () => {
    useAppStore.getState().setApiSettings("", "");
    const savedInitial = {
      provider: "openai",
      base_url: "http://gw.local:8080/v1",
      model: "qwen2.5",
      has_api_key: true,
      api_key_masked: "sk-***1111",
      configured: true,
    };

    // 1. Testing a new key on the same URL without saving must NOT set store verification
    const draftNewKey = buildChatSlotPayload(
      { provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-2", clear_api_key: false },
      savedInitial
    );
    if (isPayloadMatchingSavedConfig(draftNewKey, savedInitial)) {
      useAppStore.getState().setChatModelVerified({
        serviceBaseUrl: "", provider: "openai", baseUrl: "http://gw.local:8080/v1", model: "qwen2.5", hasApiKey: true, apiKeyMasked: "sk-***1111",
      });
    }
    expect(useAppStore.getState().chatModelVerified).toBeNull();
    expect(matchesSavedVerification(useAppStore.getState().chatModelVerified, savedInitial, "")).toBe(false);

    // 2. Saving that exact tested draft marks the saved snapshot as verified
    const testedDraft = draftNewKey;
    const saveSameDraft = buildChatSlotPayload(
      { provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-2", clear_api_key: false },
      savedInitial
    );
    expect(areChatPayloadsEqual(testedDraft, saveSameDraft)).toBe(true);
    const savedAfterKey2 = { ...savedInitial, api_key_masked: "sk-***2222" };
    useAppStore.getState().setChatModelVerified({
      serviceBaseUrl: "", provider: "openai", baseUrl: "http://gw.local:8080/v1", model: "qwen2.5", hasApiKey: true, apiKeyMasked: "sk-***2222",
    });
    expect(matchesSavedVerification(useAppStore.getState().chatModelVerified, savedAfterKey2, "")).toBe(true);

    // 3. Saving a different key without re-testing clears the old verification even if the mask collides
    const unverifiedSave = buildChatSlotPayload(
      { provider: "openai", base_url: "http://gw.local:8080/v1", model: "qwen2.5", api_key: "key-3", clear_api_key: false },
      savedAfterKey2
    );
    const exactPayloadVerified = areChatPayloadsEqual(null, unverifiedSave) || isPayloadMatchingSavedConfig(unverifiedSave, savedAfterKey2);
    expect(exactPayloadVerified).toBe(false);
    if (!exactPayloadVerified) useAppStore.getState().setChatModelVerified(null);
    expect(matchesSavedVerification(useAppStore.getState().chatModelVerified, savedAfterKey2, "")).toBe(false);
  });
});
