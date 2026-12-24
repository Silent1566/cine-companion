export interface FrameCaptureOptions {
  reason?: "change" | "user_ask";
  threshold?: number;
  minIntervalMs?: number;
  elapsedMs?: number;
}

export interface VideoKeyframe {
  grid: Uint8Array;
  diffScore: number;
  frameHash: string;
  imageBase64: string;
}

function assertGrid(grid: Uint8Array): void {
  if (grid.length !== 64) throw new RangeError("帧差网格必须包含 8×8 个亮度值。");
}

/** Area-average ITU-R BT.601 luma, including sources smaller than the target grid. */
export function computeLumaGrid8x8(rgba: Uint8ClampedArray, width: number, height: number): Uint8Array {
  if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1 || rgba.length < width * height * 4) {
    throw new RangeError("画面尺寸与像素数据不匹配。");
  }
  const grid = new Uint8Array(64);
  for (let gy = 0; gy < 8; gy += 1) {
    const y0 = Math.floor(gy * height / 8);
    const y1 = Math.max(y0 + 1, Math.floor((gy + 1) * height / 8));
    for (let gx = 0; gx < 8; gx += 1) {
      const x0 = Math.floor(gx * width / 8);
      const x1 = Math.max(x0 + 1, Math.floor((gx + 1) * width / 8));
      let luma = 0;
      for (let y = y0; y < y1; y += 1) for (let x = x0; x < x1; x += 1) {
        const index = (y * width + x) * 4;
        luma += 0.299 * rgba[index] + 0.587 * rgba[index + 1] + 0.114 * rgba[index + 2];
      }
      grid[gy * 8 + gx] = Math.round(luma / ((y1 - y0) * (x1 - x0)));
    }
  }
  return grid;
}

export function computeFrameDiffScore(prev: Uint8Array | null, next: Uint8Array): number {
  assertGrid(next);
  if (prev === null) return 1;
  assertGrid(prev);
  let difference = 0;
  for (let i = 0; i < 64; i += 1) difference += Math.abs(prev[i] - next[i]);
  return difference / (64 * 255);
}

/** A deterministic 64-bit average hash, serialized with leading zeroes. */
export function computeFrameHash(grid: Uint8Array): string {
  assertGrid(grid);
  const mean = grid.reduce((sum, value) => sum + value, 0) / 64;
  let hash = 0n;
  for (const value of grid) hash = (hash << 1n) | (value >= mean ? 1n : 0n);
  return hash.toString(16).padStart(16, "0");
}

export function shouldUploadKeyframe(diffScore: number, threshold = 0.12, minIntervalMs = 3000, elapsedMs = Infinity): boolean {
  return Number.isFinite(diffScore) && diffScore > 0 && diffScore >= Math.max(0, threshold)
    && elapsedMs >= Math.max(0, minIntervalMs);
}

/** Sample before encoding: unchanged frames never allocate a full-size JPEG. */
export function captureVideoKeyframe(video: HTMLVideoElement, prevGrid: Uint8Array | null, options: FrameCaptureOptions = {}): VideoKeyframe | null {
  const { videoWidth: width, videoHeight: height } = video;
  if (video.readyState < 2 || width < 1 || height < 1 || !Number.isFinite(width) || !Number.isFinite(height)) return null;
  const sample = document.createElement("canvas");
  sample.width = 8;
  sample.height = 8;
  const sampleContext = sample.getContext("2d", { willReadFrequently: true });
  if (!sampleContext) throw new Error("浏览器暂不支持画面采样，请更换浏览器后重试。");
  sampleContext.drawImage(video, 0, 0, 8, 8);
  const grid = computeLumaGrid8x8(sampleContext.getImageData(0, 0, 8, 8).data, 8, 8);
  const diffScore = computeFrameDiffScore(prevGrid, grid);
  if (options.reason !== "user_ask" && !shouldUploadKeyframe(diffScore, options.threshold, options.minIntervalMs, options.elapsedMs)) return null;
  const canvas = document.createElement("canvas");
  canvas.width = Math.min(640, width);
  canvas.height = Math.max(1, Math.round(height * canvas.width / width));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("浏览器暂不支持画面捕获，请更换浏览器后重试。");
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  const imageBase64 = canvas.toDataURL("image/jpeg", 0.72).split(",")[1];
  if (!imageBase64) throw new Error("画面压缩失败，请重新选择共享窗口。");
  return { grid, diffScore, frameHash: computeFrameHash(grid), imageBase64 };
}

