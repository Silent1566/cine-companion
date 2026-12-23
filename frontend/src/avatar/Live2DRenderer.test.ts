import { describe, expect, it } from "vitest";
import { applyCubismFrame, applyExpressionParameters, cleanRelative, createCubismModel, loadIndexedTextures, parseLive2DManifest, resolveMappedExpression, type CubismCoreRuntime, type CubismModel, type Live2DExpressionDefinition } from "./Live2DRenderer";
import type { AvatarCommand } from "../api/client";

describe("Live2D manifest and paths", () => {
  it("normalizes model, texture, expression and motion references", () => {
    const manifest = parseLive2DManifest({ FileReferences: {
      Moc: "model.moc3", Textures: ["textures/atlas.png"],
      Expressions: [{ Name: "smile", File: "expressions/smile.exp3.json" }],
      Motions: { Idle: [{ File: "motions/idle.motion3.json" }] },
    } });
    expect(manifest.FileReferences).toEqual({
      Moc: "model.moc3", Textures: ["textures/atlas.png"],
      Expressions: [{ Name: "smile", File: "expressions/smile.exp3.json" }],
      Motions: { Idle: [{ File: "motions/idle.motion3.json" }] },
    });
  });

  it("normalizes safe relative paths and rejects traversal", () => {
    expect(cleanRelative("model/expressions/../textures/atlas.png")).toBe("model/textures/atlas.png");
    expect(() => cleanRelative("../../outside/file.png")).toThrow(/路径越界/);
    expect(() => cleanRelative("/rooted/file.png")).toThrow(/绝对路径/);
  });

  it("preserves manifest texture indices when async loads finish out of order", async () => {
    const completions: Array<((value: string) => void) | undefined> = [];
    const loading = loadIndexedTextures(["texture-zero", "texture-one"], (_, index) => new Promise<string>(resolve => {
      completions[index] = resolve;
    }));
    completions[1]?.("decoded-texture-one");
    await Promise.resolve();
    completions[0]?.("decoded-texture-zero");
    await expect(loading).resolves.toEqual(["decoded-texture-zero", "decoded-texture-one"]);
  });
});

describe("mapped Live2D expression parameters", () => {
  it("selects the expression mapped to the current emotion", () => {
    const refs = [
      { Name: "softSmile", File: "expressions/soft.exp3.json" },
      { Name: "brightSmile", File: "expressions/bright.exp3.json" },
    ];
    expect(resolveMappedExpression({ happy: "brightSmile" }, "happy", refs)).toEqual(refs[1]);
    expect(resolveMappedExpression({ happy: "brightSmile" }, "sleepy", refs)).toBeNull();
  });

  it("applies Add, Multiply and Overwrite blend modes", () => {
    const parameters = {
      ids: ["add", "multiply", "overwrite"],
      values: new Float32Array([0.5, 0.5, 0.5]),
      minimumValues: new Float32Array([0, 0, 0]), maximumValues: new Float32Array([1, 1, 1]),
    };
    const expression: Live2DExpressionDefinition = { Parameters: [
      { Id: "add", Value: 0.2, Blend: "Add" },
      { Id: "multiply", Value: 0.4, Blend: "Multiply" },
      { Id: "overwrite", Value: 0.9, Blend: "Overwrite" },
    ] };
    applyExpressionParameters(parameters, expression);
    expect(parameters.values[0]).toBeCloseTo(0.7);
    expect(parameters.values[1]).toBeCloseTo(0.2);
    expect(parameters.values[2]).toBeCloseTo(0.9);
  });
});

describe("Cubism Core runtime upgrade", () => {
  it("creates the Core model and drives mouth plus mapped expression each frame", () => {
    const parameters = {
      ids: ["ParamMouthOpenY", "ParamAngleX", "ParamAngleY", "ParamEyeLOpen", "ParamEyeROpen"],
      values: new Float32Array([0, 0, 0, 1, 1]),
      minimumValues: new Float32Array([0, -30, -30, 0, 0]),
      maximumValues: new Float32Array([1, 30, 30, 1, 1]),
    };
    let updates = 0; let receivedMoc: unknown; let loadedBytes: ArrayBuffer | null = null;
    const model = { parameters, drawables: { renderOrders: [], textureIndices: [], vertexPositions: [], vertexUvs: [], indices: [], opacities: [] }, update: () => { updates += 1; }, release: () => undefined } as unknown as CubismModel;
    const moc = { release: () => undefined };
    const core: CubismCoreRuntime = {
      Moc: { fromArrayBuffer: buffer => { loadedBytes = buffer; return moc; } },
      Model: { fromMoc: value => { receivedMoc = value; return model; } },
    };
    const bytes = new ArrayBuffer(8); const loaded = createCubismModel(core, bytes);
    expect(loadedBytes).toBe(bytes); expect(receivedMoc).toBe(moc); expect(loaded.model).toBe(model);
    const command: AvatarCommand = { emotion: "happy", intensity: 0.8, gesture: "none", look_at: "user", speaking: true };
    const reference = resolveMappedExpression({ happy: "brightSmile" }, command.emotion, [{ Name: "brightSmile", File: "bright.exp3.json" }]);
    const expressions = new Map<string, Live2DExpressionDefinition>([["brightSmile", { Parameters: [{ Id: "ParamAngleX", Value: 6, Blend: "Add" }] }]]);
    const expression = reference?.Name ? expressions.get(reference.Name) ?? null : null;
    applyCubismFrame(model, command, 0.72, expression, 1);
    expect(parameters.values[0]).toBeCloseTo(0.72);
    expect(parameters.values[1]).toBeCloseTo(6);
    expect(updates).toBe(1);
  });
});
