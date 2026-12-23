import { buildAuthHeaders, buildAvatarFileUrl, type AvatarCommand } from "../api/client";

interface Live2DManifest {
  FileReferences?: { Textures?: string[]; Expressions?: Array<{ Name?: string; File?: string }>; Motions?: Record<string, Array<{ File?: string }>> };
}
export interface Live2DRendererOptions {
  container: HTMLElement; assetId: string; entryPath: string; baseUrl: string; token: string;
  expressionMap?: Record<string, string>; onError?: (error: Error) => void;
}

function cleanRelative(path: string): string {
  const stack: string[] = [];
  for (const segment of path.replace(/\\/g, "/").split("/")) {
    if (!segment || segment === ".") continue;
    if (segment === "..") { if (!stack.length) throw new Error("Live2D 文件路径越界"); stack.pop(); } else stack.push(segment);
  }
  return stack.join("/");
}

export class Live2DRenderer {
  private canvas: HTMLCanvasElement; private ctx: CanvasRenderingContext2D | null; private frame = 0;
  private observer: ResizeObserver | null = null; private command: AvatarCommand = { emotion: "neutral", intensity: .5, gesture: "none", look_at: "user", speaking: false };
  private mouthOpen = 0; private expressionMap: Record<string, string>; private motions: string[] = [];
  private expressions: string[] = []; private activeMotion = "idle"; private activeExpression = "";
  private accent = "#caa26b"; private disposed = false; private onError?: (error: Error) => void;
  private modelPath: string; private textureUrls: string[] = [];
  readonly cubismCoreAvailable: boolean;

  constructor(private options: Live2DRendererOptions) {
    this.expressionMap = options.expressionMap ?? {}; this.onError = options.onError;
    const entry = options.entryPath.split("/"); if (entry[0] === options.assetId) entry.shift();
    this.modelPath = cleanRelative(entry.join("/"));
    this.canvas = document.createElement("canvas"); this.canvas.className = "avatar-render-canvas live2d-canvas";
    this.canvas.setAttribute("aria-label", "Live2D 2D 影伴舞台"); options.container.append(this.canvas); this.ctx = this.canvas.getContext("2d");
    this.cubismCoreAvailable = typeof window !== "undefined" && "Live2DCubismCore" in window;
    this.resize(); if (typeof ResizeObserver !== "undefined") { this.observer = new ResizeObserver(() => this.resize()); this.observer.observe(options.container); }
    this.animate(); void this.loadManifest();
  }

  setCommand(command: AvatarCommand): void {
    this.command = command; this.activeExpression = this.expressionMap[command.emotion] ?? command.emotion;
    const candidates = this.motions.filter(name => name.toLowerCase().includes(command.emotion));
    if (command.gesture !== "none") this.activeMotion = this.motions.find(name => name.toLowerCase().includes(command.gesture.toLowerCase())) ?? this.motions[0] ?? "idle";
    else if (candidates[0]) this.activeMotion = candidates[0];
  }
  setMouthOpen(value: number): void { this.mouthOpen = Math.max(0, Math.min(1, value)); }

  private assetUrl(relative: string): string { return buildAvatarFileUrl(this.options.baseUrl, this.options.assetId, relative); }
  private async loadManifest(): Promise<void> {
    try {
      const response = await fetch(this.assetUrl(this.modelPath), { headers: buildAuthHeaders(this.options.token) });
      if (!response.ok) throw new Error(`Live2D 配置载入失败（${response.status}）`);
      const manifest = await response.json() as Live2DManifest;
      this.expressions = (manifest.FileReferences?.Expressions ?? []).map(expression => expression.Name).filter((name): name is string => Boolean(name));
      this.motions = Object.keys(manifest.FileReferences?.Motions ?? {});
      const directory = this.modelPath.split("/").slice(0, -1).join("/");
      for (const texture of manifest.FileReferences?.Textures ?? []) {
        try {
          const relative = cleanRelative(`${directory}/${texture}`); const url = this.assetUrl(relative);
          const imageResponse = await fetch(url, { headers: buildAuthHeaders(this.options.token) });
          if (!imageResponse.ok) continue; const imageUrl = URL.createObjectURL(await imageResponse.blob()); this.textureUrls.push(imageUrl);
          const image = new Image(); image.src = imageUrl; await image.decode().catch(() => undefined);
          if (image.complete && image.naturalWidth > 0) {
            const sample = document.createElement("canvas"); sample.width = 1; sample.height = 1; const context = sample.getContext("2d");
            if (context) { context.drawImage(image, 0, 0, 1, 1); const [r, g, b] = context.getImageData(0, 0, 1, 1).data; this.accent = `rgb(${r}, ${g}, ${b})`; }
          }
        } catch { /* an optional texture must not break the local preview */ }
      }
    } catch (error) { if (!this.disposed) this.onError?.(error instanceof Error ? error : new Error("Live2D 素材载入失败")); }
  }

  private resize(): void {
    const rect = this.options.container.getBoundingClientRect(); const ratio = Math.min(window.devicePixelRatio || 1, 2);
    this.canvas.width = Math.max(1, Math.floor(rect.width * ratio)); this.canvas.height = Math.max(1, Math.floor(rect.height * ratio));
  }

  private animate = (): void => {
    if (this.disposed) return; const ctx = this.ctx; const width = this.canvas.width; const height = this.canvas.height;
    if (ctx && width && height) {
      const ratio = Math.min(width, height) / 340; const time = performance.now() / 1000;
      ctx.clearRect(0, 0, width, height); ctx.save(); ctx.translate(width / 2, height / 2); ctx.scale(ratio, ratio);
      const gesture = this.command.gesture.toLowerCase();
      const tilt = gesture === "bow" ? .11 : gesture === "shrug" ? -.06 : this.command.look_at === "left" ? -.045 : this.command.look_at === "right" ? .045 : this.command.look_at === "screen" ? -.025 : 0;
      ctx.rotate(tilt + Math.sin(time * .55) * .012); ctx.translate(0, Math.sin(time * 1.25) * 3);
      ctx.fillStyle = "rgba(16,18,20,.88)"; ctx.beginPath(); ctx.ellipse(0, 130, 93, 34, 0, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = this.accent; ctx.globalAlpha = .2; ctx.beginPath(); ctx.ellipse(0, -74, 104, 112, 0, 0, Math.PI * 2); ctx.fill(); ctx.globalAlpha = 1;
      ctx.strokeStyle = this.accent; ctx.lineWidth = 2; ctx.beginPath(); ctx.ellipse(0, -103, 78, 18, -.08, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = "#393139"; ctx.beginPath(); ctx.ellipse(0, 85, 78, 62, 0, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#40333a"; ctx.beginPath(); ctx.ellipse(0, -14, 82, 91, 0, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#312b34"; ctx.beginPath(); ctx.ellipse(0, -61, 83, 51, 0, Math.PI, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#f8e6d8"; const eyeY = this.command.emotion === "sleepy" ? -13 : -24;
      for (const [index, eyeX] of [-26, 26].entries()) { const wink = gesture === "wink" && index === 0; ctx.beginPath(); ctx.ellipse(eyeX, eyeY, 8, wink ? 2.5 : this.command.emotion === "sleepy" ? 3.5 : 9, 0, 0, Math.PI * 2); ctx.fill(); if (!wink) { ctx.fillStyle = "#393039"; ctx.beginPath(); ctx.arc(eyeX + (this.command.look_at === "screen" ? -2 : 0), eyeY, 4, 0, Math.PI * 2); ctx.fill(); ctx.fillStyle = "#f8e6d8"; } }
      const expression = this.activeExpression.toLowerCase();
      const happy = expression.includes("happy") || expression.includes("smile") || expression.includes("joy");
      const surprised = expression.includes("surpris") || expression.includes("shock");
      const sad = expression.includes("sad") || expression.includes("touch") || expression.includes("tender");
      const annoyed = expression.includes("angry") || expression.includes("annoy") || expression.includes("frown");
      ctx.strokeStyle = "#794852"; ctx.lineWidth = 5; ctx.lineCap = "round"; ctx.beginPath();
      if (surprised) { ctx.fillStyle = "#794852"; ctx.ellipse(0, 20, 6 + this.mouthOpen * 4, 8 + this.mouthOpen * 8, 0, 0, Math.PI * 2); ctx.fill(); }
      else if (happy || gesture === "laugh") { ctx.ellipse(0, 17, 13, 5 + this.mouthOpen * 12, 0, 0.08 * Math.PI, .92 * Math.PI); ctx.stroke(); }
      else { ctx.moveTo(-10, 20 + (sad ? 4 : 0)); ctx.quadraticCurveTo(0, 20 + (annoyed ? 5 : sad ? 5 : 0) + this.mouthOpen * 7, 10, 20 + (sad ? 4 : 0)); ctx.stroke(); }
      if (annoyed || sad) { ctx.strokeStyle = "#54414a"; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(-36, -38); ctx.lineTo(-18, -41); ctx.moveTo(18, -41); ctx.lineTo(36, -38); ctx.stroke(); }
      if (gesture === "wave" || gesture === "cheer") { ctx.strokeStyle = this.accent; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(72, 72); ctx.quadraticCurveTo(106, 34 + Math.sin(time * 5) * 8, 95, 5); ctx.stroke(); }
      ctx.fillStyle = "rgba(229,212,192,.72)"; ctx.font = "12px system-ui"; ctx.textAlign = "center";
      const motionLabel = this.activeMotion !== "idle" ? `动作 · ${this.activeMotion}` : this.motions.length ? `已读取 ${this.motions.length} 组动作` : "本地模型清单已读取";
      ctx.fillText(this.cubismCoreAvailable ? `Cubism Core · ${motionLabel}` : `${motionLabel} · Canvas 适配舞台`, 0, 169);
      ctx.restore();
    }
    this.frame = requestAnimationFrame(this.animate);
  };

  dispose(): void {
    this.disposed = true; cancelAnimationFrame(this.frame); this.observer?.disconnect();
    for (const url of this.textureUrls) URL.revokeObjectURL(url); this.textureUrls = []; this.canvas.remove();
  }
}
