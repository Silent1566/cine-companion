import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, type VRM } from "@pixiv/three-vrm";
import { buildAuthHeaders, type AvatarCommand } from "../api/client";

export interface VrmRendererOptions { container: HTMLElement; fileUrl: string; token: string; onError?: (error: Error) => void }

export class VrmRenderer {
  private canvas: HTMLCanvasElement; private renderer: THREE.WebGLRenderer; private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100); private clock = new THREE.Clock();
  private frame = 0; private observer: ResizeObserver | null = null; private vrm: VRM | null = null;
  private blobUrl: string | null = null; private command: AvatarCommand = { emotion: "neutral", intensity: .5, gesture: "none", look_at: "user", speaking: false };
  private mouthOpen = 0; private disposed = false; private onError?: (error: Error) => void;

  constructor(options: VrmRendererOptions) {
    this.onError = options.onError; this.canvas = document.createElement("canvas"); this.canvas.className = "avatar-render-canvas";
    this.canvas.setAttribute("aria-label", "用户导入的 VRM 虚拟影伴"); options.container.append(this.canvas);
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, alpha: true, antialias: true, powerPreference: "low-power" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2)); this.renderer.setClearColor(0x000000, 0);
    this.scene.add(new THREE.HemisphereLight(0xffe9d3, 0x3b3039, 2));
    const key = new THREE.DirectionalLight(0xffd5a4, 3); key.position.set(-2, 4, 6); this.scene.add(key);
    this.camera.position.set(0, 1.15, 3.8); this.observeSize(options.container); this.animate(); void this.load(options.fileUrl, options.token);
  }

  setCommand(command: AvatarCommand): void { this.command = command; this.updateExpressions(); }
  setMouthOpen(value: number): void { this.mouthOpen = Math.max(0, Math.min(1, value)); this.vrm?.expressionManager?.setValue("aa", this.mouthOpen); }

  private async load(fileUrl: string, token: string): Promise<void> {
    try {
      const response = await fetch(fileUrl, { headers: buildAuthHeaders(token) });
      if (!response.ok) throw new Error(`VRM 下载失败（${response.status}）`);
      const blob = await response.blob(); this.blobUrl = URL.createObjectURL(blob);
      const loader = new GLTFLoader(); loader.register(parser => new VRMLoaderPlugin(parser));
      const gltf = await loader.loadAsync(this.blobUrl);
      if (this.disposed) { URL.revokeObjectURL(this.blobUrl); this.blobUrl = null; return; }
      URL.revokeObjectURL(this.blobUrl); this.blobUrl = null;
      const model = gltf.userData.vrm as VRM | undefined;
      if (!model) throw new Error("这份文件没有可识别的 VRM 形象");
      this.vrm = model; model.scene.position.set(0, -0.45, 0); this.scene.add(model.scene); this.updateExpressions();
    } catch (error) {
      if (this.blobUrl) URL.revokeObjectURL(this.blobUrl); this.blobUrl = null;
      if (!this.disposed) this.onError?.(error instanceof Error ? error : new Error("VRM 载入失败"));
    }
  }

  private updateExpressions(): void {
    const manager = this.vrm?.expressionManager; if (!manager) return;
    const names = ["happy", "angry", "sad", "surprised", "relaxed"];
    for (const name of names) manager.setValue(name, 0);
    const selected: Record<AvatarCommand["emotion"], string> = { neutral: "relaxed", happy: "happy", amused: "happy", surprised: "surprised", thinking: "relaxed", touched: "sad", annoyed: "angry", sleepy: "relaxed" };
    if (this.command.emotion !== "neutral") manager.setValue(selected[this.command.emotion], this.command.intensity);
    manager.setValue("aa", this.mouthOpen);
  }

  private observeSize(container: HTMLElement): void {
    const resize = (): void => { const rect = container.getBoundingClientRect(); const width = Math.max(1, rect.width); const height = Math.max(1, rect.height); this.renderer.setSize(width, height, false); this.camera.aspect = width / height; this.camera.updateProjectionMatrix(); };
    resize(); if (typeof ResizeObserver !== "undefined") { this.observer = new ResizeObserver(resize); this.observer.observe(container); }
  }

  private animate = (): void => {
    if (this.disposed) return; const delta = Math.min(this.clock.getDelta(), .05); const time = this.clock.elapsedTime;
    if (this.vrm) {
      const chest = this.vrm.humanoid?.getNormalizedBoneNode("chest"); if (chest) chest.rotation.x = Math.sin(time * 1.1) * .025;
      const blink = Math.max(0, Math.sin(time * .8 - 1) - .94) * 16; this.vrm.expressionManager?.setValue("blink", Math.min(1, blink));
      this.vrm.update(delta);
    }
    this.renderer.render(this.scene, this.camera); this.frame = requestAnimationFrame(this.animate);
  };

  dispose(): void {
    this.disposed = true; cancelAnimationFrame(this.frame); this.observer?.disconnect();
    if (this.blobUrl) URL.revokeObjectURL(this.blobUrl);
    this.scene.traverse(object => { if (object instanceof THREE.Mesh) { object.geometry.dispose(); const materials = Array.isArray(object.material) ? object.material : [object.material]; for (const material of materials) material.dispose(); } });
    this.renderer.dispose(); this.renderer.forceContextLoss(); this.canvas.remove(); this.vrm = null;
  }
}
