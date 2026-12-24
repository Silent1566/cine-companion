import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type McpPreset, type McpServer } from "../api/client";
import { useAppStore, TOOLS_ENABLED_STORAGE_KEY } from "../stores/appStore";
import { buildMcpPayload, draftFromPreset, draftFromServer, formatMcpError, McpConnectionPreview, McpServerEditor, parseMcpArgs, parseAllowedTools } from "./McpSettingsPanel";

const preset: McpPreset = {
  id: "dsh-free-search", name: "DSH 免费联网搜索", transport: "stdio", command: "npx",
  args: ["-y", "dsh-free-search-mcp"], url: "", timeout_seconds: 30, allowed_tools: [],
  description: "无需密钥的联网搜索", docs_url: "https://www.npmjs.com/package/dsh-free-search-mcp",
};
const saved: McpServer = {
  id: "search", name: "搜索", transport: "stdio", enabled: true, command: "node", args: ["server.js"],
  env_keys: ["API_KEY"], env_masked: { API_KEY: "••••abcd" }, url: "", header_keys: ["Authorization"],
  headers_masked: { Authorization: "••••wxyz" }, timeout_seconds: 30, allowed_tools: [], description: "",
};
const initialStore = useAppStore.getState();
afterEach(() => { useAppStore.setState(initialStore, true); vi.unstubAllGlobals(); });

describe("MCP settings drafts", () => {
  it("prefills the free-search preset without secret values", () => {
    const draft = draftFromPreset(preset);
    expect(buildMcpPayload(draft)).toMatchObject({ name: "DSH 免费联网搜索", transport: "stdio", command: "npx", args: ["-y", "dsh-free-search-mcp"], allowed_tools: [] });
    expect(draft.envRows).toEqual([]);
    expect(draft.headerRows).toEqual([]);
  });

  it("parses newline, quoted space and JSON argument lists without losing paths", () => {
    expect(parseMcpArgs("-y\ndsh-free-search-mcp\n--verbose")).toEqual(["-y", "dsh-free-search-mcp", "--verbose"]);
    expect(parseMcpArgs("-y dsh-free-search-mcp --label \"two words\"")).toEqual(["-y", "dsh-free-search-mcp", "--label", "two words"]);
    expect(parseMcpArgs(JSON.stringify(["C:\\tools\\server.js", "--verbose"]))).toEqual(["C:\\tools\\server.js", "--verbose"]);
    expect(parseMcpArgs("\"C:\\Program Files\\server.js\" --verbose")).toEqual(["C:\\Program Files\\server.js", "--verbose"]);
    expect(() => parseMcpArgs("[1, true]")).toThrow(/参数/);
    expect(() => parseMcpArgs("--label \"unfinished")).toThrow(/引号/);
  });

  it("normalizes an optional comma-separated tool allowlist", () => {
    expect(parseAllowedTools(" search, fetch , search，web_query\nlookup ")).toEqual(["search", "fetch", "web_query", "lookup"]);
    expect(parseAllowedTools("  ")).toEqual([]);
  });

  it("preserves saved secrets by leaving masked values out of the request", () => {
    const draft = draftFromServer(saved);
    expect(draft.envRows[0].value).toBe("");
    expect(draft.headerRows[0].value).toBe("");
    const payload = buildMcpPayload(draft);
    expect(payload.env).toBeUndefined();
    expect(payload.headers).toBeUndefined();
    expect(JSON.stringify(payload)).not.toContain("abcd");
    expect(JSON.stringify(payload)).not.toContain("wxyz");
  });

  it("sends only changed secrets and explicit removals / clear flags", () => {
    const draft = draftFromServer(saved);
    draft.envRows[0].value = "replacement";
    draft.envRows.push({ key: "OLD_KEY", value: "", masked: "••••", removed: true });
    draft.headerRows[0].removed = true;
    draft.clearHeaders = true;
    const payload = buildMcpPayload(draft);
    expect(payload.env).toEqual({ API_KEY: "replacement" });
    expect(payload.remove_env_keys).toEqual(["OLD_KEY"]);
    expect(payload.remove_header_keys).toEqual(["Authorization"]);
    expect(payload.clear_headers).toBe(true);
    expect(payload.headers).toBeUndefined();
  });

  it("renders password inputs with masked placeholders and never saved values", () => {
    const html = renderToStaticMarkup(<McpServerEditor draft={draftFromServer(saved)} onChange={() => undefined} onSave={() => undefined} onTest={() => undefined} onCancel={() => undefined} busy={false} />);
    expect(html).toContain("type=\"password\"");
    expect(html).toContain("••••abcd");
    expect(html).not.toContain("value=\"••••abcd\"");
    expect(html).toContain("测试连接");
    expect(html).toContain("留空保留");
  });

  it("reports authentication and disconnected failures with recovery guidance", () => {
    expect(formatMcpError(new ApiError("Unauthorized", 401))).toMatch(/鉴权|Token/);
    expect(formatMcpError(new Error("无法连接到影伴服务"))).toContain("无法连接到影伴服务");
  });

  it("does not mix a quick server test preview into another open draft", () => {
    const result = { ok: true, server_name: "其他服务", latency_ms: 20, isDraft: false, tools: [{ qualified_name: "other.search", name: "search", server_id: "other", server_name: "其他服务", description: "搜索", input_schema: {}, is_builtin: false }] };
    const html = renderToStaticMarkup(<McpConnectionPreview result={result} draft={draftFromPreset(preset)} onToggle={() => undefined} />);
    expect(html).toContain("search");
    expect(html).not.toContain("aria-pressed");
  });

  it("lets a form-origin test preview select tools for that draft", () => {
    const draft = draftFromPreset(preset); draft.allowedToolsText = "search";
    const result = { ok: true, server_name: "搜索", latency_ms: 20, isDraft: true, tools: [{ qualified_name: "search.search", name: "search", server_id: "search", server_name: "搜索", description: "搜索", input_schema: {}, is_builtin: false }] };
    const html = renderToStaticMarkup(<McpConnectionPreview result={result} draft={draft} onToggle={() => undefined} />);
    expect(html).toContain('aria-pressed="true"');
  });
});

describe("live tool lookup store", () => {
  it("updates one call from running to done and retains other turns", () => {
    const store = useAppStore.getState();
    store.updateToolCall({ turn_id: "turn-1", call_id: "call-1", tool_name: "search", server_name: "DSH 免费联网搜索", status: "running" });
    store.updateToolCall({ turn_id: "turn-2", call_id: "call-2", tool_name: "lookup", server_name: "影视片库", status: "running" });
    store.updateToolCall({ turn_id: "turn-1", call_id: "call-1", tool_name: "search", server_name: "DSH 免费联网搜索", status: "done", duration_ms: 420, summary: "已找到" });
    expect(useAppStore.getState().toolCalls["turn-1"]).toHaveLength(1);
    expect(useAppStore.getState().toolCalls["turn-1"][0]).toMatchObject({ status: "done", duration_ms: 420, summary: "已找到" });
    expect(useAppStore.getState().toolCalls["turn-2"][0].status).toBe("running");
  });

  it("retains an error status and clears tool calls on persona switch", () => {
    useAppStore.getState().updateToolCall({ turn_id: "turn-1", call_id: "call-1", tool_name: "search", server_name: "搜索", status: "error", summary: "服务暂不可达" });
    expect(useAppStore.getState().toolCalls["turn-1"][0].status).toBe("error");
    useAppStore.getState().selectPersona("another-persona");
    expect(useAppStore.getState().toolCalls).toEqual({});
  });

  it("persists only the non-secret enabled preference, not tool summaries", () => {
    const writes: Array<[string, string]> = [];
    vi.stubGlobal("localStorage", { getItem: () => null, setItem: (key: string, value: string) => writes.push([key, value]) });
    useAppStore.getState().setToolsEnabled(false);
    expect(useAppStore.getState().toolsEnabled).toBe(false);
    expect(writes).toEqual([[TOOLS_ENABLED_STORAGE_KEY, "false"]]);
  });
});
