import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { InstalledPlugin, PluginCatalogItem, PluginSettingField } from "../api/ecosystemTypes";
import { buildSettingsPatch, formatContributionLabel, PluginCard, PluginHubPage, PluginImport } from "./PluginHubPage";

const schema: PluginSettingField[] = [
  { key: "title", type: "string", label: "片单名", default: "周末", required: true, description: "片单的显示名称" },
  { key: "limit", type: "number", label: "数量", default: 5, required: false, description: "" },
  { key: "notify", type: "boolean", label: "提醒", default: true, required: false, description: "" },
  { key: "key", type: "secret", label: "访问密钥", default: "", required: true, description: "" },
];

const item: PluginCatalogItem = {
  id: "weekend", name: "周末片单", version: "1.2.0", author: "影迷小组", description: "推荐值得重看的电影",
  icon: "film", tags: [], permissions: ["network"], contribution_kinds: ["tools", "media_sources"],
  installed: false, enabled: false, official: true,
};
const plugin: InstalledPlugin = {
  id: item.id, name: item.name, version: item.version, enabled: true, installed_at: "", updated_at: "",
  source_type: "catalog", source_ref: item.id, load_error: "", settings: { limit: 0, notify: false, key: "****1234" },
  manifest: {
    ...item, api_version: "1", homepage: "", entrypoint: "plugin.py", settings_schema: schema,
    tools: [], personas: [], watch_hooks: [], media_sources: ["weekend"], voice_providers: [],
  },
};
const actions = { busy: false, run: async () => true };
const renderCard = (data: InstalledPlugin | PluginCatalogItem) => renderToStaticMarkup(<PluginCard plugin={data} {...actions} />);

describe("formatContributionLabel", () => {
  it("labels all SDK extensions and keeps unfamiliar kinds readable", () => {
    expect(["tools", "personas", "media_sources", "voice_providers", "watch_hooks", "extra"].map(formatContributionLabel))
      .toEqual(["工具", "角色包", "片源", "语音", "陪看钩子", "extra"]);
  });
});

describe("buildSettingsPatch", () => {
  it("sends only changed schema fields and preserves numeric zero and false", () => {
    const draft = { title: "首映", limit: "0", notify: false, other: "not in schema" };
    expect(buildSettingsPatch(schema, draft, { limit: 2, notify: true })).toEqual({ title: "首映", limit: 0, notify: false });
    expect(buildSettingsPatch(schema, { title: "周末", limit: "0", notify: false }, plugin.settings)).toEqual({});
  });

  it("does not turn an empty or invalid number into zero or NaN", () => {
    for (const limit of ["", " ", "not-a-number", "Infinity"]) {
      expect(buildSettingsPatch(schema, { limit }, { limit: 4 })).toEqual({});
    }
  });

  it("never submits stored masks or empty secrets and allows a replacement", () => {
    for (const key of ["", "  ", "****1234"]) {
      expect(buildSettingsPatch(schema, { key, limit: "2.5" }, plugin.settings)).toEqual({ limit: 2.5 });
    }
    expect(buildSettingsPatch(schema, { key: "replacement" }, plugin.settings)).toEqual({ key: "replacement" });
  });
});

describe("PluginHubPage server rendering", () => {
  it("exposes navigation, live summary and developer reference before data arrives", () => {
    const html = renderToStaticMarkup(<PluginHubPage />);
    expect(html.match(/role="tab"/g)).toHaveLength(3);
    for (const text of ["已安装插件", "生态市场", "导入本地 / ZIP 插件", "工具", "陪看钩子", "热重载插件", "docs/plugins/plugin-sdk.md"]) {
      expect(html).toContain(text);
    }
  });

  it("renders escaped load failures, permissions and installed controls without preconfirming removal", () => {
    const html = renderCard({ ...plugin, load_error: "缺少 <plugin.py>" });
    for (const text of [item.name, item.version, item.author, "工具", "片源", "network", "缺少 &lt;plugin.py&gt;", "插件设置", "卸载"]) {
      expect(html).toContain(text);
    }
    expect(html).toContain('aria-checked="true"');
    expect(html).not.toContain("确认卸载");
    expect(renderCard({ ...plugin, enabled: false })).toContain('aria-checked="false"');
  });

  it("uses schema defaults without overwriting falsy settings, with a placeholder-only secret", () => {
    const html = renderCard(plugin);
    for (const type of ["text", "number", "checkbox", "password"]) expect(html).toContain(`type="${type}"`);
    expect(html).toContain('value="周末"');
    expect(html).toContain('value="0"');
    expect(html).not.toMatch(/<input[^>]+checked=/);
    expect(html).toMatch(/placeholder="[^"]*\*{4}1234/);
    expect(html).not.toContain('value="****1234"');
    expect(renderCard({ ...plugin, settings: { key: "unmasked-token" } })).not.toContain("unmasked-token");
  });

  it("distinguishes official offers from installed community plugins", () => {
    const offer = renderCard(item);
    for (const text of ["官方", item.description, "片源", "network", "一键安装并启用"]) expect(offer).toContain(text);
    const installed = renderCard({ ...item, official: false, installed: true });
    expect(installed).toContain("社区");
    expect(installed).toContain("已安装");
    expect(installed).not.toContain("一键安装并启用");
  });

  it("separates local community review and upgrade from one-click official installs", () => {
    const local = { ...item, official: false, compatible: true, digest: "reviewed" };
    const offer = renderCard(local);
    expect(offer).toContain("审查并安装");
    expect(offer).not.toContain("一键安装并启用");
    const update = { ...local, installed: true, update_available: true };
    expect(renderCard(update)).toContain("审查并升级");
    const incompatible = { ...local, compatible: false, compatibility_error: "不兼容 SDK" };
    expect(renderCard(incompatible)).toContain("不兼容 SDK");
    expect(renderCard(incompatible)).not.toContain("审查并安装");
  });

  it("offers ZIP and directory import alongside a manifest example", () => {
    const html = renderToStaticMarkup(<PluginImport {...actions} />);
    expect(html).toContain("没有沙箱");
    expect(html).toContain('type="file"');
    expect(html).toContain('accept=".zip');
    for (const text of ["本地目录", "manifest.json", "plugin.py", "api_version", "contributes"]) expect(html).toContain(text);
  });
});
