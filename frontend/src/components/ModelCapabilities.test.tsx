import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  associationFor, canSaveAssociation, changeTarget, isLoopbackGateway,
  setVisionConsent, toggleSlot, type ModelAssociation,
} from "../api/modelAssociation";
import { ModelCapabilities } from "./ModelCapabilities";

const target = { provider: "openai", base_url: "https://relay.test/v1", model: "custom" };
const catalog = { "qwen3.5:4b": ["chat", "vision", "tools", "thinking"] };
const empty: ModelAssociation = { slots: [] };
const vision = toggleSlot(empty, "vision");
const consented = setVisionConsent(vision, { ...target, api_key: "not-in-grant" }, true);

function render(model = target, value = empty, dedicated: string[] = []) {
  return renderToStaticMarkup(<ModelCapabilities target={model} catalog={catalog} value={value}
    dedicated={dedicated} disabled={false} onChange={() => {}} />);
}

describe("主模型能力", () => {
  it("recognizes only catalog entries and never checks a box based on a label", () => {
    const known = render({ ...target, model: "qwen3.5:4b" });
    for (const name of ["目录参考", "对话", "视觉", "工具调用", "思考"]) expect(known).toContain(name);
    expect(known).not.toContain("checked");
    for (const model of ["custom", "qwen3.5:4b-custom", "constructor"]) {
      const markup = render({ ...target, model });
      expect(markup).toContain("能力未验证");
      expect(markup.match(/type="checkbox"/g)).toHaveLength(5);
      for (const text of ["视觉", "记忆", "向量", "语音合成", "语音识别"]) expect(markup).toContain(text);
      expect(markup).not.toMatch(/TMDB|豆瓣|<input[^>]+type="password"/);
    }
  });

  it("requires a target-specific, credential-free image opt-in and drops it when unlinked", () => {
    expect(canSaveAssociation(vision, target)).toBe(false);
    expect(render(target, vision)).toContain("影片帧会发送到");
    expect(render(target, vision)).toContain(target.base_url);
    expect(consented).toEqual({ slots: ["vision"], vision_consent: target });
    expect(canSaveAssociation(consented, target)).toBe(true);
    const noVision = toggleSlot(toggleSlot(consented, "memory"), "vision");
    expect(noVision).toEqual({ slots: ["memory"] });
    expect(canSaveAssociation(toggleSlot(noVision, "vision"), target)).toBe(false);
    expect(empty.slots).toEqual([]);
    expect(setVisionConsent(consented, target, false)).toEqual(vision);
  });

  it("resets on endpoint, provider and model changes, not on an equivalent URL", () => {
    for (const next of [{ model: "v2" }, { base_url: "https://relay.test/other" }, { provider: "ollama" }]) {
      const other = { ...target, ...next };
      expect(changeTarget(consented, target, other)).toEqual(empty);
      expect(canSaveAssociation(consented, other)).toBe(false);
    }
    expect(changeTarget(consented, target, { ...target, base_url: "https://RELAY.test:443/v1/" })).toEqual(consented);
  });

  it("distinguishes local from remote and explains dedicated slots and microphone use", () => {
    for (const host of ["127.0.0.1", "[::1]", "localhost"]) {
      const local = { ...target, base_url: `http://${host}:11434/v1` };
      expect(canSaveAssociation(vision, local)).toBe(true);
      expect(render(local, vision)).not.toContain("影片帧会发送到");
    }
    for (const host of ["localhost.remote.test", "127.0.0.1.relay.test", "192.168.1.5"]) {
      expect(isLoopbackGateway(`http://${host}/v1`)).toBe(false);
    }
    expect(render(target, empty, ["vision"])).toContain("独立配置优先");
    expect(render(target, toggleSlot(empty, "stt"))).toContain("录音");
  });

  it("rehydrates saved state without turning legacy or explicitly disabled slots into new links", () => {
    expect(associationFor(undefined)).toEqual(empty);
    expect(associationFor({ slot: "chat", ...target })).toEqual({ slots: ["memory"] });
    expect(associationFor({ slot: "chat", ...target, association: empty })).toEqual(empty);
    expect(associationFor({ slot: "chat", ...target, association: consented })).toEqual(consented);
  });
});
