import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("zustand", async importOriginal => {
  const actual = await importOriginal<typeof import("zustand")>();
  return {
    ...actual,
    create: ((createState: unknown) => {
      const createStore = actual.create as unknown as (initializer: unknown) => {
        getState: () => unknown;
        subscribe: (listener: () => void) => () => void;
      };
      const store = createStore(createState);
      const wrapped = ((selector?: (s: unknown) => unknown) => {
        const snap = () => (selector ? selector(store.getState()) : store.getState());
        return React.useSyncExternalStore(store.subscribe, snap, snap);
      }) as unknown as typeof store;
      return Object.assign(wrapped, store);
    }) as unknown as typeof actual.create,
  };
});
import type { AvatarAsset, AvatarCommand, AvatarEmotion, Persona } from "../api/client";
import { CompanionStagePage } from "../pages/CompanionStagePage";
import { useAppStore } from "../stores/appStore";
import { AvatarStage } from "./AvatarStage";
import { formatAssetOptionLabel, getStageAssetTitle } from "./portraitRegistry";
import { ProceduralCompanion, portraitPose } from "./ProceduralCompanion";

const resting: AvatarCommand = { emotion: "neutral", intensity: 0.8, gesture: "none", look_at: "user", speaking: false };
const base = { command: resting, mouthOpen: 0, baseUrl: "", token: "" };
const cast = [
  ["persona-default", "builtin-default-3d", "ying"],
  ["persona-male", "builtin-male", "che"],
  ["persona-pet", "builtin-pet", "chestnut"],
] as const;

describe("built-in portraits", () => {
  it.each(cast)("renders %s by asset id, not a mutable display name", (_, id, portrait) => {
    const asset: AvatarAsset = { id, name: "内置 3D 形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} };
    const html = renderToStaticMarkup(<AvatarStage {...base} asset={asset} />);
    expect(html).toContain(`data-portrait="${portrait}"`);
    expect(html).toContain("<clipPath");
    expect(html).not.toContain("内置 3D");
  });

  it("leaves the stage to the external renderer when a custom asset is selected", () => {
    for (const format of ["vrm", "live2d"] as const) {
      const asset = { id: "custom", name: "阿澈", format, entry_path: "custom/a", is_builtin: false, expression_map: {} };
      const html = renderToStaticMarkup(<AvatarStage {...base} asset={asset} />);
      expect(html).not.toContain("data-portrait=");
      expect(html).toContain("阿澈");
    }
  });

  it("shows all three shortcuts and keeps reassigned artwork even before the asset list loads", () => {
    const before = useAppStore.getState();
    const personas: Persona[] = cast.map(([id, avatar_asset_id], i) => ({
      id, avatar_asset_id, name: `名字${i}`, user_nickname: "", watch_chattiness: "balanced",
      system_persona: "", speaking_style: "", tagline: "", tts_voice: "",
    }));
    personas.push({ ...personas[0], id: "my-persona", name: "改名后", avatar_asset_id: "builtin-pet" });
    useAppStore.setState({
      personas,
      activePersonaId: "my-persona",
      messages: [{ id: "old-turn", role: "user", content: "只属于小影的聊天", createdAt: Date.now() }],
    });
    try {
      const html = renderToStaticMarkup(<CompanionStagePage />);
      expect(html.match(/aria-pressed=/g)).toHaveLength(3);
      expect(html).toContain("改名后");
      expect(html.match(/data-portrait="chestnut"/g)).toHaveLength(2);
      const ids = [...html.matchAll(/ id="([^"]+)"/g)].map(match => match[1]);
      useAppStore.getState().selectPersona("persona-pet");
      expect(useAppStore.getState().activePersonaId).toBe("persona-pet");
      expect(useAppStore.getState().messages).toEqual([]);
      expect(new Set(ids).size).toBe(ids.length);
      for (const match of html.matchAll(/url\(#([^)]+)\)/g)) expect(ids).toContain(match[1]);
    } finally {
      useAppStore.setState(before, true);
    }
  });

  it("provides eight different expressions, gaze, wink, gestures, reduced motion and bounded lip sync", () => {
    const emotions: AvatarEmotion[] = ["neutral", "happy", "amused", "surprised", "thinking", "touched", "annoyed", "sleepy"];
    const poses = emotions.map(emotion => JSON.stringify(portraitPose({ ...resting, emotion }, 0)));
    expect(new Set(poses).size).toBe(8);
    const pose = portraitPose({ ...resting, look_at: "right", gesture: "wink" }, 0.65);
    expect(parseFloat(pose["--look-x"])).toBeGreaterThan(0);
    expect(parseFloat(portraitPose({ ...resting, look_at: "left" }, 0)["--look-x"])).toBeLessThan(0);
    expect(pose["--left-lid"]).toBeLessThan(pose["--right-lid"]);
    expect(pose["--jaw"]).toBeGreaterThan(portraitPose(resting, 0)["--jaw"]);
    expect(portraitPose(resting, 4)).toEqual(portraitPose(resting, 1));
    expect(portraitPose(resting, -2)).toEqual(portraitPose(resting, 0));
    expect(portraitPose(resting, NaN)).toEqual(portraitPose(resting, 0));
    const reduced = portraitPose({ ...resting, look_at: "right", gesture: "wave" }, 0.2, { reducedMotion: true });
    const normal = portraitPose({ ...resting, look_at: "right", gesture: "wave" }, 0.2, { reducedMotion: false });
    expect(reduced["--tail-speed"]).toBe("0s");
    expect(Math.abs(parseFloat(reduced["--head-rot"]))).toBeLessThan(Math.abs(parseFloat(normal["--head-rot"])));
  });

  it("avoids mislabeling built-in assets as 3D while preserving VRM and Live2D labels", () => {
    const builtinLegacy: AvatarAsset = { id: "builtin-default-3d", name: "内置 3D 形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} };
    const builtinMigrated: AvatarAsset = { id: "builtin-pet", name: "栗子·程序化形象", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} };
    const builtinRenamed: AvatarAsset = { id: "builtin-male", name: "自定义阿澈", format: "builtin_procedural", entry_path: "", is_builtin: true, expression_map: {} };
    const vrmAsset: AvatarAsset = { id: "v1", name: "雪乃", format: "vrm", entry_path: "v1/a.vrm", is_builtin: false, expression_map: {} };
    const live2dAsset: AvatarAsset = { id: "l1", name: "星见", format: "live2d", entry_path: "l1/m.model3.json", is_builtin: false, expression_map: {} };
    expect(getStageAssetTitle(builtinLegacy)).not.toMatch(/3D/i);
    expect(getStageAssetTitle(builtinMigrated)).toBe("栗子 · 原创萌宠立绘");
    expect(getStageAssetTitle(builtinRenamed)).toBe("自定义阿澈");
    expect(formatAssetOptionLabel(builtinLegacy)).not.toMatch(/3D/i);
    expect(formatAssetOptionLabel(vrmAsset)).toContain("VRM 3D");
    expect(formatAssetOptionLabel(live2dAsset)).toContain("Live2D");
  });

  it("mounts and cleans up ProceduralCompanion fallback without leaking DOM or throwing", () => {
    const attrs = new Map<string, string>();
    const styles = new Map<string, string>();
    let removed = false;
    const fakeNode = {
      className: "",
      dataset: {} as Record<string, string>,
      style: { setProperty: (k: string, v: string) => styles.set(k, v) },
      setAttribute: (k: string, v: string) => attrs.set(k, v),
      remove: () => { removed = true; },
    };
    const appended: unknown[] = [];
    const fakeHost = { append: (el: unknown) => appended.push(el) } as unknown as HTMLElement;
    const origDocument = globalThis.document;
    (globalThis as unknown as { document: { createElement: () => unknown } }).document = {
      createElement: () => fakeNode,
    };
    try {
      const companion = new ProceduralCompanion(fakeHost, "builtin-male");
      expect(appended).toHaveLength(1);
      expect(fakeNode.dataset.portrait).toBe("che");
      companion.setCommand({ ...resting, emotion: "surprised", speaking: true });
      companion.setMouthOpen(0.7);
      expect(fakeNode.dataset.emotion).toBe("surprised");
      expect(styles.get("--jaw")).toBe("0.7");
      companion.dispose();
      expect(removed).toBe(true);
      companion.setMouthOpen(0.1);
      expect(styles.get("--jaw")).toBe("0.7");
    } finally {
      (globalThis as unknown as { document: unknown }).document = origDocument;
    }
  });
});
