import * as THREE from "three";
import { buildAuthHeaders, buildAvatarFileUrl, type AvatarCommand } from "../api/client";

export interface Live2DExpressionParameter { Id: string; Value: number; Blend?: "Add" | "Multiply" | "Overwrite" | string }
export interface Live2DExpressionDefinition { Parameters?: Live2DExpressionParameter[] }
export interface Live2DExpressionReference { Name?: string; File?: string }
export interface Live2DMotionReference { File?: string; FadeInTime?: number; FadeOutTime?: number }
export interface Live2DManifest {
  FileReferences?: {
    Moc?: string; Textures?: string[]; Expressions?: Live2DExpressionReference[];
    Motions?: Record<string, Live2DMotionReference[]>;
  };
}
export interface CubismParameters { ids: string[]; values: Float32Array; minimumValues?: Float32Array; maximumValues?: Float32Array; defaultValues?: Float32Array }
export interface CubismDrawables {
  renderOrders: ArrayLike<number>; textureIndices: ArrayLike<number>;
  vertexPositions: ArrayLike<ArrayLike<number>>; vertexUvs: ArrayLike<ArrayLike<number>>;
  indices: ArrayLike<ArrayLike<number>>; opacities: ArrayLike<number>;
}
export interface CubismModel { parameters: CubismParameters; drawables: CubismDrawables; update(): void; release(): void }
export interface CubismMoc { release(): void }
export interface CubismCoreRuntime { Moc: { fromArrayBuffer(buffer: ArrayBuffer): CubismMoc | null }; Model: { fromMoc(moc: CubismMoc): CubismModel | null } }
declare global { interface Window { Live2DCubismCore?: CubismCoreRuntime } }
export interface Live2DRendererOptions { container: HTMLElement; assetId: string; entryPath: string; baseUrl: string; token: string; expressionMap?: Record<string, string>; onError?: (error: Error) => void }

export function cleanRelative(path: string): string {
  const normalized = path.replace(/\\/g, "/");
  if (normalized.startsWith("/") || /^[a-zA-Z]:/.test(normalized)) throw new Error("Live2D 不允许绝对路径");
  const stack: string[] = [];
  for (const segment of normalized.split("/")) {
    if (!segment || segment === ".") continue;
    if (segment === "..") { if (!stack.length) throw new Error("Live2D 文件路径越界"); stack.pop(); } else stack.push(segment);
  }
  if (!stack.length) throw new Error("Live2D 文件路径不能为空");
  return stack.join("/");
}

export function parseLive2DManifest(raw: unknown): Live2DManifest {
  if (!raw || typeof raw !== "object") throw new Error("Live2D 模型清单格式无效");
  const refs = (raw as { FileReferences?: unknown }).FileReferences;
  if (!refs || typeof refs !== "object") throw new Error("Live2D 模型清单缺少 FileReferences");
  const value = refs as Record<string, unknown>;
  const textList = (input: unknown): string[] => Array.isArray(input) ? input.filter((item): item is string => typeof item === "string") : [];
  const expressions = Array.isArray(value.Expressions) ? value.Expressions.filter((entry): entry is Live2DExpressionReference => Boolean(entry && typeof entry === "object")).map(entry => {
    const item = entry as Record<string, unknown>; return { ...(typeof item.Name === "string" ? { Name: item.Name } : {}), ...(typeof item.File === "string" ? { File: item.File } : {}) };
  }) : [];
  const motions: Record<string, Live2DMotionReference[]> = {};
  if (value.Motions && typeof value.Motions === "object") for (const [name, entries] of Object.entries(value.Motions as Record<string, unknown>)) {
    if (Array.isArray(entries)) motions[name] = entries.filter(item => item && typeof item === "object").map(item => {
      const motion = item as Record<string, unknown>; return { ...(typeof motion.File === "string" ? { File: motion.File } : {}), ...(typeof motion.FadeInTime === "number" ? { FadeInTime: motion.FadeInTime } : {}), ...(typeof motion.FadeOutTime === "number" ? { FadeOutTime: motion.FadeOutTime } : {}) };
    });
  }
  return { FileReferences: { ...(typeof value.Moc === "string" ? { Moc: value.Moc } : {}), Textures: textList(value.Textures), Expressions: expressions, Motions: motions } };
}

export function resolveMappedExpression(expressionMap: Record<string, string>, emotion: string, references: Live2DExpressionReference[]): Live2DExpressionReference | null {
  const target = expressionMap[emotion]; if (!target) return null;
  return references.find(reference => reference.Name === target) ?? references.find(reference => reference.File === target) ?? null;
}

export function loadIndexedTextures<T>(references: readonly string[], load: (reference: string, index: number) => Promise<T | null>): Promise<Array<T | null>> {
  return Promise.all(references.map((reference, index) => load(reference, index)));
}

function parameterIndex(parameters: CubismParameters, id: string): number { return parameters.ids.indexOf(id); }
function setParameter(parameters: CubismParameters, id: string, value: number): void {
  const index = parameterIndex(parameters, id); if (index < 0) return;
  const minimum = parameters.minimumValues?.[index] ?? -Infinity; const maximum = parameters.maximumValues?.[index] ?? Infinity;
  parameters.values[index] = Math.max(minimum, Math.min(maximum, value));
}

export function applyExpressionParameters(parameters: CubismParameters, expression: Live2DExpressionDefinition | null, baseValues?: Float32Array): void {
  if (!expression?.Parameters) return;
  for (const entry of expression.Parameters) {
    const index = parameterIndex(parameters, entry.Id); if (index < 0 || !Number.isFinite(entry.Value)) continue;
    const base = baseValues?.[index] ?? parameters.values[index] ?? 0;
    const blend = (entry.Blend ?? "Overwrite").toLowerCase();
    const value = blend === "add" ? base + entry.Value : blend === "multiply" ? base * entry.Value : entry.Value;
    setParameter(parameters, entry.Id, value);
  }
}

export function createCubismModel(core: CubismCoreRuntime, buffer: ArrayBuffer): { moc: CubismMoc; model: CubismModel } {
  const moc = core.Moc.fromArrayBuffer(buffer); if (!moc) throw new Error("Cubism Core 无法解析 moc3 文件");
  try { const model = core.Model.fromMoc(moc); if (!model) throw new Error("Cubism Core 无法创建模型"); return { moc, model }; }
  catch (error) { moc.release(); throw error; }
}

export function applyCubismFrame(model: CubismModel, command: AvatarCommand, mouthOpen: number, expression: Live2DExpressionDefinition | null, timeSeconds: number, baseValues?: Float32Array): void {
  const parameters = model.parameters;
  if (baseValues) parameters.values.set(baseValues); else if (parameters.defaultValues) parameters.values.set(parameters.defaultValues);
  setParameter(parameters, "ParamMouthOpenY", Math.max(0, Math.min(1, mouthOpen)));
  const lookX = command.look_at === "left" ? -12 : command.look_at === "right" ? 12 : command.look_at === "screen" ? -5 : 0;
  const gestureX = command.gesture === "nod" ? Math.sin(timeSeconds * 7) * 4 : command.gesture === "shrug" ? 3 : 0;
  const breath = Math.sin(timeSeconds * 1.15) * 1.5;
  setParameter(parameters, "ParamAngleX", lookX + gestureX); setParameter(parameters, "ParamAngleY", (command.look_at === "screen" ? -4 : 0) + breath);
  setParameter(parameters, "ParamBodyAngleX", (command.gesture === "shrug" ? 4 : 0) + Math.sin(timeSeconds * 1.15) * 1.2);
  const blink = Math.max(0, Math.sin(timeSeconds * 0.75 - 1) - 0.94) * 16; const sleepy = command.emotion === "sleepy" ? 0.48 : 1;
  const wink = command.gesture === "wink" ? 0 : 1;
  setParameter(parameters, "ParamEyeLOpen", Math.max(0, sleepy * wink * (1 - Math.min(1, blink))));
  setParameter(parameters, "ParamEyeROpen", Math.max(0, sleepy * (1 - Math.min(1, blink))));
  applyExpressionParameters(parameters, expression); model.update();
}

interface LoadedTexture { image: HTMLImageElement; url: string; texture: THREE.Texture }
interface DrawableMesh { mesh: THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>; geometry: THREE.BufferGeometry }
const expressionTint: Record<AvatarCommand["emotion"], string> = { neutral: "#caa26b", happy: "#edbd7e", amused: "#e6a870", surprised: "#a9c8d0", thinking: "#8f9dae", touched: "#d78d91", annoyed: "#ca7770", sleepy: "#9189aa" };

export class Live2DRenderer {
  private canvas: HTMLCanvasElement; private ctx: CanvasRenderingContext2D | null; private frame = 0;
  private observer: ResizeObserver | null = null; private command: AvatarCommand = { emotion: "neutral", intensity: .5, gesture: "none", look_at: "user", speaking: false };
  private mouthOpen = 0; private expressionMap: Record<string, string>; private motions: string[] = [];
  private expressionReferences: Live2DExpressionReference[] = []; private expressionDefinitions = new Map<string, Live2DExpressionDefinition>();
  private activeMotion = "idle"; private activeExpression: Live2DExpressionDefinition | null = null; private activeExpressionName = "";
  private textures: Array<LoadedTexture | null> = []; private disposed = false; private onError?: (error: Error) => void;
  private modelPath: string; private objectUrls: string[] = []; private loading = true; private loadIssue: string | null = null;
  private model: CubismModel | null = null; private moc: CubismMoc | null = null; private baseParameterValues: Float32Array | null = null;
  private coreRenderer: THREE.WebGLRenderer | null = null; private coreScene = new THREE.Scene();
  private coreCamera = new THREE.OrthographicCamera(-1, 1, 1, -1, .1, 10); private drawableMeshes: DrawableMesh[] = [];
  readonly cubismCoreAvailable: boolean;
  get usingCubismCore(): boolean { return this.model !== null && this.coreRenderer !== null; }

  constructor(private options: Live2DRendererOptions) {
    this.expressionMap = options.expressionMap ?? {}; this.onError = options.onError;
    const entry = options.entryPath.split("/"); if (entry[0] === options.assetId) entry.shift(); this.modelPath = cleanRelative(entry.join("/"));
    this.canvas = document.createElement("canvas"); this.canvas.className = "avatar-render-canvas live2d-canvas";
    this.canvas.setAttribute("aria-label", "Live2D 2D 影伴舞台"); options.container.append(this.canvas); this.ctx = this.canvas.getContext("2d");
    this.cubismCoreAvailable = typeof window !== "undefined" && Boolean(window.Live2DCubismCore);
    this.resize(); if (typeof ResizeObserver !== "undefined") { this.observer = new ResizeObserver(() => this.resize()); this.observer.observe(options.container); }
    this.animate(); void this.loadManifest();
  }

  setCommand(command: AvatarCommand): void {
    this.command = command; const reference = resolveMappedExpression(this.expressionMap, command.emotion, this.expressionReferences);
    this.activeExpressionName = reference?.Name ?? ""; this.activeExpression = reference?.Name ? this.expressionDefinitions.get(reference.Name) ?? null : null;
    const candidates = this.motions.filter(name => name.toLowerCase().includes(command.emotion));
    if (command.gesture !== "none") this.activeMotion = this.motions.find(name => name.toLowerCase().includes(command.gesture.toLowerCase())) ?? this.motions[0] ?? "idle";
    else if (candidates[0]) this.activeMotion = candidates[0];
  }
  setMouthOpen(value: number): void { this.mouthOpen = Math.max(0, Math.min(1, value)); }
  private assetUrl(relative: string): string { return buildAvatarFileUrl(this.options.baseUrl, this.options.assetId, cleanRelative(relative)); }
  private async fetchAsset(relative: string): Promise<Response> {
    const path = cleanRelative(relative); const response = await fetch(this.assetUrl(path), { headers: buildAuthHeaders(this.options.token) });
    if (!response.ok) throw new Error(`Live2D 素材载入失败（${response.status}）`); return response;
  }
  private relativeToModel(path: string): string { const directory = this.modelPath.split("/").slice(0, -1).join("/"); return cleanRelative(directory ? `${directory}/${path}` : path); }

  private async loadManifest(): Promise<void> {
    try {
      const manifest = parseLive2DManifest(await (await this.fetchAsset(this.modelPath)).json());
      if (this.disposed) return;
      const refs = manifest.FileReferences ?? {}; this.expressionReferences = refs.Expressions ?? []; this.motions = Object.keys(refs.Motions ?? {});
      await Promise.all((refs.Expressions ?? []).map(async reference => {
        if (!reference.Name || !reference.File) return;
        try { const file = this.relativeToModel(reference.File); this.expressionDefinitions.set(reference.Name, await (await this.fetchAsset(file)).json() as Live2DExpressionDefinition); }
        catch { /* a missing optional expression leaves the neutral texture renderer available */ }
      }));
      if (this.disposed) return;
      this.selectActiveExpression();
      const texturePaths = refs.Textures ?? []; this.textures = texturePaths.map(() => null);
      const loadedTextures = await loadIndexedTextures(texturePaths, async (reference, index) => {
        try {
          const blob = await (await this.fetchAsset(this.relativeToModel(reference))).blob(); const url = URL.createObjectURL(blob);
          if (this.disposed) { URL.revokeObjectURL(url); return null; } this.objectUrls.push(url);
          const image = new Image(); image.src = url; await image.decode();
          if (this.disposed) return null;
          if (!image.naturalWidth || !image.naturalHeight) throw new Error("Live2D 纹理为空");
          const loaded = { image, url, texture: new THREE.Texture(image) }; this.textures[index] = loaded; return loaded;
        } catch { return null; /* other textures may still provide a usable preview */ }
      });
      if (this.disposed) return;
      this.textures = loadedTextures;
      const hasTexture = this.textures.some(texture => texture !== null);
      if (!hasTexture && (refs.Textures?.length ?? 0) > 0) this.loadIssue = "纹理文件无法解码";
      if (this.cubismCoreAvailable && refs.Moc && hasTexture) {
        try { await this.upgradeToCubism(this.relativeToModel(refs.Moc)); }
        catch (error) { this.releaseCubism(); this.loadIssue = error instanceof Error ? `${error.message}，正在使用纹理预览` : "Cubism 初始化失败，正在使用纹理预览"; }
      }
    } catch (error) { this.loadIssue = error instanceof Error ? error.message : "Live2D 素材载入失败"; if (!this.disposed) this.onError?.(error instanceof Error ? error : new Error(this.loadIssue)); }
    finally { this.loading = false; }
  }

  private selectActiveExpression(): void {
    const reference = resolveMappedExpression(this.expressionMap, this.command.emotion, this.expressionReferences);
    this.activeExpressionName = reference?.Name ?? ""; this.activeExpression = reference?.Name ? this.expressionDefinitions.get(reference.Name) ?? null : null;
  }

  private async upgradeToCubism(mocPath: string): Promise<void> {
    const core = typeof window !== "undefined" ? window.Live2DCubismCore : undefined; if (!core) return;
    const response = await this.fetchAsset(mocPath); const bytes = await response.arrayBuffer();
    if (this.disposed) return;
    const loaded = createCubismModel(core, bytes); this.moc = loaded.moc; this.model = loaded.model; this.baseParameterValues = loaded.model.parameters.defaultValues?.slice() ?? loaded.model.parameters.values.slice();
    try { this.initializeCoreRenderer(); } catch (error) { this.releaseCubism(); throw error; }
  }

  private initializeCoreRenderer(): void {
    if (!this.model || typeof WebGLRenderingContext === "undefined") throw new Error("当前环境不支持 Live2D WebGL");
    const canvas = document.createElement("canvas"); canvas.className = "avatar-render-canvas live2d-canvas"; canvas.setAttribute("aria-label", "Live2D Cubism Core 形象舞台");
    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "low-power" });
    this.coreRenderer = renderer;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2)); renderer.setClearColor(0x000000, 0); renderer.outputColorSpace = THREE.SRGBColorSpace; renderer.sortObjects = true;
    this.coreCamera.position.z = 3; this.coreCamera.updateProjectionMatrix();
    for (const item of this.textures) if (item) { item.texture.colorSpace = THREE.SRGBColorSpace; item.texture.needsUpdate = true; }
    this.drawableMeshes = [];
    const count = this.model.drawables.vertexPositions.length;
    for (let index = 0; index < count; index += 1) {
      const geometry = new THREE.BufferGeometry();
      const positions = this.model.drawables.vertexPositions[index] ?? []; const uvs = this.model.drawables.vertexUvs[index] ?? []; const indices = this.model.drawables.indices[index] ?? [];
      geometry.setAttribute("position", new THREE.BufferAttribute(this.toVectorPositions(positions), 3));
      geometry.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(Array.from(uvs)), 2)); geometry.setIndex(Array.from(indices));
      const textureIndex = this.model.drawables.textureIndices[index] ?? -1; const texture = this.textures[textureIndex]?.texture ?? null;
      const material = new THREE.MeshBasicMaterial({ map: texture, transparent: true, opacity: this.model.drawables.opacities[index] ?? 1, side: THREE.DoubleSide, depthTest: false, depthWrite: false });
      const mesh = new THREE.Mesh(geometry, material); mesh.renderOrder = this.model.drawables.renderOrders[index] ?? index; this.coreScene.add(mesh);
      this.drawableMeshes.push({ mesh, geometry });
    }
    this.canvas.replaceWith(canvas); this.canvas = canvas; this.ctx = null; this.resize();
  }
  private toVectorPositions(values: ArrayLike<number>): Float32Array {
    const result = new Float32Array(Math.floor(values.length / 2) * 3);
    for (let index = 0; index + 1 < values.length; index += 2) { result[(index / 2) * 3] = values[index] ?? 0; result[(index / 2) * 3 + 1] = values[index + 1] ?? 0; }
    return result;
  }
  private updateCoreMeshes(): void {
    if (!this.model) return; const drawables = this.model.drawables;
    for (let index = 0; index < this.drawableMeshes.length; index += 1) {
      const drawable = this.drawableMeshes[index]; if (!drawable) continue;
      const position = drawable.geometry.getAttribute("position") as THREE.BufferAttribute; const nextPositions = this.toVectorPositions(drawables.vertexPositions[index] ?? []);
      if (position.array.length === nextPositions.length) { (position.array as Float32Array).set(nextPositions); position.needsUpdate = true; }
      const uvs = drawable.geometry.getAttribute("uv") as THREE.BufferAttribute; const nextUvs = drawables.vertexUvs[index] ?? [];
      if (uvs.array.length === nextUvs.length) { (uvs.array as Float32Array).set(Array.from(nextUvs)); uvs.needsUpdate = true; }
      drawable.geometry.setIndex(Array.from(drawables.indices[index] ?? [])); drawable.geometry.computeBoundingSphere();
      drawable.mesh.renderOrder = drawables.renderOrders[index] ?? index; drawable.mesh.material.opacity = Math.max(0, Math.min(1, drawables.opacities[index] ?? 1)); drawable.mesh.visible = drawable.mesh.material.opacity > 0;
    }
  }

  private resize(): void {
    const rect = this.options.container.getBoundingClientRect(); const ratio = Math.min(window.devicePixelRatio || 1, 2);
    const width = Math.max(1, Math.floor(rect.width * ratio)); const height = Math.max(1, Math.floor(rect.height * ratio));
    this.canvas.width = width; this.canvas.height = height; if (this.coreRenderer) this.coreRenderer.setSize(Math.max(1, rect.width), Math.max(1, rect.height), false);
  }
  private animate = (): void => {
    if (this.disposed) return; const time = performance.now() / 1000;
    if (this.model && this.coreRenderer) {
      applyCubismFrame(this.model, this.command, this.mouthOpen, this.activeExpression, time, this.baseParameterValues ?? undefined);
      this.updateCoreMeshes(); this.coreRenderer.render(this.coreScene, this.coreCamera);
    } else this.drawTexturePreview(time);
    this.frame = requestAnimationFrame(this.animate);
  };

  private drawTexturePreview(time: number): void {
    const ctx = this.ctx; const width = this.canvas.width; const height = this.canvas.height; if (!ctx || width <= 0 || height <= 0) return;
    ctx.clearRect(0, 0, width, height); const ratio = Math.min(width, height); ctx.save(); ctx.translate(width / 2, height / 2);
    const expressionParams = this.activeExpression?.Parameters ?? [];
    const param = (needle: string): number => expressionParams.find(item => item.Id.toLowerCase().includes(needle.toLowerCase()))?.Value ?? 0;
    const gesture = this.command.gesture.toLowerCase(); const mappedAngle = param("AngleX") / 30;
    const lookTilt = this.command.look_at === "left" ? -.055 : this.command.look_at === "right" ? .055 : this.command.look_at === "screen" ? -.025 : 0;
    const tilt = lookTilt + Math.max(-.14, Math.min(.14, mappedAngle * .14)) + (gesture === "bow" ? .1 : gesture === "shrug" ? -.045 : 0) + Math.sin(time * .5) * .008;
    const breathScale = 1 + Math.sin(time * 1.1) * .012; const speakingScale = 1 + this.mouthOpen * .018;
    ctx.rotate(tilt); ctx.scale(breathScale, breathScale * speakingScale);
    const yOffset = Math.sin(time * 1.15) * height * .012 - param("AngleY") / 30 * height * .04;
    const images = this.textures.filter((texture): texture is LoadedTexture => texture !== null).map(texture => texture.image);
    if (images.length) {
      const columns = Math.ceil(Math.sqrt(images.length)); const rows = Math.ceil(images.length / columns);
      const areaWidth = width * .78; const areaHeight = height * .83; const cellWidth = areaWidth / columns; const cellHeight = areaHeight / rows;
      images.forEach((image, index) => {
        const column = index % columns; const row = Math.floor(index / columns); const fit = Math.min((cellWidth * .92) / image.naturalWidth, (cellHeight * .92) / image.naturalHeight);
        const drawWidth = image.naturalWidth * fit; const drawHeight = image.naturalHeight * fit;
        const x = -areaWidth / 2 + column * cellWidth + (cellWidth - drawWidth) / 2; const y = -areaHeight / 2 + row * cellHeight + (cellHeight - drawHeight) / 2 + yOffset;
        ctx.save(); ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = "high"; ctx.drawImage(image, x, y, drawWidth, drawHeight);
        const expressionStrength = expressionParams.reduce((total, item) => total + Math.abs(item.Value), 0);
        const eyeOpen = Math.min(param("EyeLOpen") || 1, param("EyeROpen") || 1);
        const overlayAlpha = Math.min(.16, Math.max(.015, expressionStrength * this.command.intensity * .018 + (1 - eyeOpen) * .025));
        if (this.activeExpression) { ctx.globalCompositeOperation = "source-atop"; ctx.globalAlpha = overlayAlpha; ctx.fillStyle = expressionTint[this.command.emotion]; ctx.fillRect(x, y, drawWidth, drawHeight); ctx.globalAlpha = 1; ctx.globalCompositeOperation = "source-over"; }
        ctx.restore();
      });
      if (this.mouthOpen > .025) {
        ctx.save(); ctx.globalAlpha = .15 + this.mouthOpen * .22; ctx.fillStyle = expressionTint[this.command.emotion]; ctx.beginPath(); ctx.ellipse(0, height * .41, ratio * (.025 + this.mouthOpen * .018), ratio * .004, 0, 0, Math.PI * 2); ctx.fill(); ctx.restore();
      }
    } else if (!this.loading) {
      ctx.fillStyle = "#b7aa96"; ctx.textAlign = "center"; ctx.font = `500 ${Math.max(12, ratio * .035)}px system-ui`;
      ctx.fillText(this.loadIssue ?? "此模型清单未包含可预览纹理", 0, 0);
    } else {
      ctx.strokeStyle = expressionTint[this.command.emotion]; ctx.globalAlpha = .65 + Math.sin(time * 1.5) * .15; ctx.lineWidth = Math.max(1, ratio * .004); ctx.beginPath(); ctx.arc(0, 0, ratio * (.035 + this.mouthOpen * .012), time, time + Math.PI * 1.45); ctx.stroke(); ctx.globalAlpha = 1;
    }
    ctx.restore();
  }

  private releaseCubism(): void {
    for (const drawable of this.drawableMeshes) { drawable.geometry.dispose(); drawable.mesh.material.dispose(); } this.drawableMeshes = [];
    for (const child of [...this.coreScene.children]) this.coreScene.remove(child);
    this.model?.release(); this.model = null; this.moc?.release(); this.moc = null; this.baseParameterValues = null;
    if (this.coreRenderer) { this.coreRenderer.dispose(); this.coreRenderer.forceContextLoss(); this.coreRenderer = null; }
    if (!this.disposed && this.canvas.getContext("webgl")) {
      const fallback = document.createElement("canvas"); fallback.className = "avatar-render-canvas live2d-canvas"; fallback.setAttribute("aria-label", "Live2D 2D 影伴舞台");
      this.canvas.replaceWith(fallback); this.canvas = fallback; this.ctx = fallback.getContext("2d"); this.resize();
    }
  }
  dispose(): void {
    this.disposed = true; cancelAnimationFrame(this.frame); this.observer?.disconnect(); this.releaseCubism();
    for (const texture of this.textures) texture?.texture.dispose(); this.textures = [];
    for (const url of this.objectUrls) URL.revokeObjectURL(url); this.objectUrls = []; this.canvas.remove();
  }
}
