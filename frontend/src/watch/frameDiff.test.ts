import { afterEach, describe, expect, it, vi } from "vitest";
import { captureVideoKeyframe, computeFrameDiffScore, computeFrameHash, computeLumaGrid8x8, shouldUploadKeyframe } from "./frameDiff";

afterEach(() => vi.unstubAllGlobals());

function rgbaFrame(red: number, green: number, blue: number, width = 8, height = 8) {
  return new Uint8ClampedArray(Array.from({ length: width * height }, () => [red, green, blue, 255]).flat());
}

describe("8×8 luma frame sampling", () => {
  it("computes a 64-cell BT.601 grid and handles very small source frames", () => {
    expect(Array.from(computeLumaGrid8x8(rgbaFrame(255, 0, 0), 8, 8))).toEqual(Array(64).fill(76));
    expect(Array.from(computeLumaGrid8x8(rgbaFrame(0, 255, 0, 1, 1), 1, 1))).toEqual(Array(64).fill(150));
  });

  it("averages all pixels in each grid cell instead of sampling a single corner", () => {
    const rgba = rgbaFrame(0, 0, 0, 16, 8);
    for (let y = 0; y < 8; y += 1) for (let x = 1; x < 16; x += 2) rgba.set([255, 255, 255, 255], (y * 16 + x) * 4);
    expect(Array.from(computeLumaGrid8x8(rgba, 16, 8))).toEqual(Array(64).fill(128));
  });

  it("yields zero difference for identical frames and does not upload them", () => {
    const grid = computeLumaGrid8x8(rgbaFrame(80, 90, 100), 8, 8);
    const score = computeFrameDiffScore(grid, grid.slice());
    expect(score).toBe(0);
    expect(shouldUploadKeyframe(score)).toBe(false);
  });

  it("uploads an initial or significantly changed frame after the minimum interval", () => {
    const black = new Uint8Array(64);
    const white = new Uint8Array(64).fill(255);
    expect(computeFrameDiffScore(null, white)).toBe(1);
    expect(computeFrameDiffScore(black, white)).toBe(1);
    expect(shouldUploadKeyframe(1, 0.12, 3000, 3000)).toBe(true);
    expect(shouldUploadKeyframe(1, 0.12, 3000, 2999)).toBe(false);
    expect(shouldUploadKeyframe(0.05, 0.12, 3000, 5000)).toBe(false);
    expect(shouldUploadKeyframe(Number.NaN)).toBe(false);
  });

  it("produces a stable, hand-derived sixteen-hex average hash", () => {
    const grid = new Uint8Array(Array.from({ length: 64 }, (_, i) => i % 2 === 0 ? 255 : 0));
    expect(computeFrameHash(grid)).toBe("aaaaaaaaaaaaaaaa");
    expect(computeFrameHash(grid.slice())).toBe("aaaaaaaaaaaaaaaa");
    expect(computeFrameHash(new Uint8Array(64))).toBe("ffffffffffffffff");
  });

  it("rejects invalid dimensions and non-8×8 grids", () => {
    expect(() => computeLumaGrid8x8(new Uint8ClampedArray(0), 0, 0)).toThrow();
    expect(() => computeLumaGrid8x8(new Uint8ClampedArray(4), 8, 8)).toThrow();
    expect(() => computeFrameDiffScore(new Uint8Array(63), new Uint8Array(64))).toThrow();
    expect(() => computeFrameHash(new Uint8Array(1))).toThrow();
  });
});

describe("browser keyframe capture", () => {
  function canvasFixture() {
    const drawImage = vi.fn();
    const toDataURL = vi.fn(() => "data:image/jpeg;base64,aW1hZ2U=");
    const canvases: Array<{ width: number; height: number; getContext: unknown; toDataURL: typeof toDataURL }> = [];
    vi.stubGlobal("document", { createElement: () => {
      const canvas = { width: 0, height: 0, getContext: () => ({ drawImage, getImageData: () => ({ data: rgbaFrame(0, 0, 0) }) }), toDataURL };
      canvases.push(canvas);
      return canvas;
    } });
    const video = { videoWidth: 1920, videoHeight: 1080, readyState: 2 } as HTMLVideoElement;
    return { video, canvases, toDataURL };
  }

  it("encodes only triggered frames as a 640px JPEG with quality 0.72", () => {
    const { video, canvases, toDataURL } = canvasFixture();
    const frame = captureVideoKeyframe(video, null, { elapsedMs: 4000 });
    expect(frame).toMatchObject({ diffScore: 1, frameHash: "ffffffffffffffff", imageBase64: "aW1hZ2U=" });
    expect(frame?.grid).toHaveLength(64);
    expect(canvases[1]).toMatchObject({ width: 640, height: 360 });
    expect(toDataURL).toHaveBeenCalledWith("image/jpeg", 0.72);
  });

  it("skips an unchanged frame before JPEG encoding but forces user-requested capture", () => {
    const { video, toDataURL } = canvasFixture();
    expect(captureVideoKeyframe(video, new Uint8Array(64), { elapsedMs: 4000 })).toBeNull();
    expect(toDataURL).not.toHaveBeenCalled();
    expect(captureVideoKeyframe(video, new Uint8Array(64), { reason: "user_ask", elapsedMs: 0 })?.diffScore).toBe(0);
    expect(toDataURL).toHaveBeenCalledTimes(1);
  });

  it("does not capture an unloaded video", () => {
    const { video, toDataURL } = canvasFixture();
    expect(captureVideoKeyframe({ ...video, readyState: 0 } as HTMLVideoElement, null)).toBeNull();
    expect(toDataURL).not.toHaveBeenCalled();
  });
});
