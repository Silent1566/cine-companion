import * as THREE from "three";
import type { AvatarCommand } from "../api/client";

const emotionTint: Record<AvatarCommand["emotion"], string> = {
  neutral: "#edc8b1", happy: "#f4cfb8", amused: "#f3ccb4", surprised: "#f3cdb7",
  thinking: "#dec2b3", touched: "#efbdb8", annoyed: "#d8a99d", sleepy: "#d5b9aa",
};

export class ProceduralCompanion {
  private host: HTMLElement; private canvas: HTMLCanvasElement; private renderer: THREE.WebGLRenderer | null = null;
  private scene = new THREE.Scene(); private camera = new THREE.PerspectiveCamera(34, 1, 0.1, 50);
  private clock = new THREE.Clock(); private frame = 0; private observer: ResizeObserver | null = null;
  private command: AvatarCommand = { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false };
  private mouthOpen = 0; private fallback = false; private head: THREE.Group | null = null;
  private body: THREE.Mesh | null = null; private mouth: THREE.Mesh | null = null;
  private leftEye: THREE.Group | null = null; private rightEye: THREE.Group | null = null;
  private leftPupil: THREE.Mesh | null = null; private rightPupil: THREE.Mesh | null = null;
  private leftBrow: THREE.Mesh | null = null; private rightBrow: THREE.Mesh | null = null;
  private halo: THREE.Mesh | null = null; private arm: THREE.Group | null = null;
  private headMaterial: THREE.MeshStandardMaterial | null = null; private context2d: CanvasRenderingContext2D | null = null;

  constructor(host: HTMLElement) {
    this.host = host; this.canvas = document.createElement("canvas");
    this.canvas.className = "avatar-render-canvas"; this.canvas.setAttribute("aria-label", "程序化虚拟影伴");
    host.append(this.canvas);
    try {
      this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, alpha: true, antialias: true, powerPreference: "low-power" });
      this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      this.renderer.setClearColor(0x000000, 0);
      this.renderer.outputColorSpace = THREE.SRGBColorSpace;
      this.buildScene(); this.observeSize(); this.animate();
    } catch {
      this.fallback = true; this.canvas.remove();
      this.canvas = document.createElement("canvas"); this.canvas.className = "avatar-render-canvas avatar-render-fallback";
      this.canvas.setAttribute("aria-label", "Canvas 2D 程序化虚拟影伴"); host.append(this.canvas);
      this.context2d = this.canvas.getContext("2d"); this.observeSize(); this.animateFallback();
    }
  }

  setCommand(command: AvatarCommand): void {
    this.command = { ...command, intensity: Math.max(0, Math.min(1, command.intensity)) };
    if (this.headMaterial) this.headMaterial.color.set(emotionTint[command.emotion]);
  }
  setMouthOpen(value: number): void { this.mouthOpen = Math.max(0, Math.min(1, value)); }

  private buildScene(): void {
    this.camera.position.set(0, 0.05, 7);
    this.scene.add(new THREE.HemisphereLight(0xffe4ce, 0x30262a, 2.2));
    const key = new THREE.DirectionalLight(0xffd7aa, 3.4); key.position.set(-3, 4, 6); this.scene.add(key);
    const fill = new THREE.DirectionalLight(0x8f9db4, 1.1); fill.position.set(4, 1, -3); this.scene.add(fill);
    const figure = new THREE.Group(); this.head = new THREE.Group(); figure.add(this.head);
    const skin = new THREE.MeshStandardMaterial({ color: emotionTint.neutral, roughness: 0.68 }); this.headMaterial = skin;
    const face = new THREE.Mesh(new THREE.SphereGeometry(0.78, 40, 36), skin); face.scale.set(0.88, 1.02, 0.72); this.head.add(face);
    const hair = new THREE.Mesh(new THREE.SphereGeometry(0.75, 40, 24, 0, Math.PI * 2, 0, Math.PI * 0.55), new THREE.MeshStandardMaterial({ color: 0x37303a, roughness: 0.82 }));
    hair.position.set(0, 0.26, 0.03); hair.scale.set(0.95, 0.94, 0.78); this.head.add(hair);
    for (const side of [-1, 1]) {
      const ear = new THREE.Mesh(new THREE.SphereGeometry(0.23, 24, 18), new THREE.MeshStandardMaterial({ color: 0xd5a98f, roughness: 0.72 }));
      ear.position.set(side * 0.73, 0.2, -0.01); ear.scale.set(0.62, 1.08, 0.52); this.head.add(ear);
      const inner = new THREE.Mesh(new THREE.SphereGeometry(0.12, 20, 16), new THREE.MeshStandardMaterial({ color: 0xb98277, roughness: 0.8 }));
      inner.position.set(side * 0.77, 0.2, 0.105); inner.scale.set(0.55, 1, 0.4); this.head.add(inner);
    }
    const makeEye = (x: number): THREE.Group => {
      const eye = new THREE.Group(); eye.position.set(x, 0.02, 0.58);
      const white = new THREE.Mesh(new THREE.SphereGeometry(0.12, 24, 18), new THREE.MeshStandardMaterial({ color: 0xfff7ed, roughness: 0.4 })); eye.add(white);
      const pupil = new THREE.Mesh(new THREE.SphereGeometry(0.055, 20, 16), new THREE.MeshStandardMaterial({ color: 0x372d36, roughness: 0.28 })); pupil.position.set(0, -0.004, 0.087); eye.add(pupil);
      const glint = new THREE.Mesh(new THREE.SphereGeometry(0.018, 12, 12), new THREE.MeshBasicMaterial({ color: 0xffffff })); glint.position.set(-0.016, 0.025, 0.135); eye.add(glint);
      this.head?.add(eye); return eye;
    };
    this.leftEye = makeEye(-0.27); this.rightEye = makeEye(0.27);
    this.leftPupil = this.leftEye.children[1] as THREE.Mesh; this.rightPupil = this.rightEye.children[1] as THREE.Mesh;
    for (const side of [-1, 1]) {
      const cheek = new THREE.Mesh(new THREE.SphereGeometry(0.095, 18, 14), new THREE.MeshBasicMaterial({ color: 0xcf8580, transparent: true, opacity: 0.22 }));
      cheek.position.set(side * 0.47, -0.2, 0.55); this.head.add(cheek);
      const brow = new THREE.Mesh(new THREE.BoxGeometry(0.19, 0.035, 0.035), new THREE.MeshStandardMaterial({ color: 0x4b3840, roughness: 0.8 }));
      brow.position.set(side * 0.27, 0.22, 0.64); brow.rotation.z = side * -0.08; this.head.add(brow);
      if (side < 0) this.leftBrow = brow; else this.rightBrow = brow;
    }
    const mouth = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 18), new THREE.MeshStandardMaterial({ color: 0x673b43, roughness: 0.56 }));
    mouth.position.set(0, -0.31, 0.57); mouth.scale.set(0.18, 0.05, 0.035); this.head.add(mouth); this.mouth = mouth;
    const lip = new THREE.Mesh(new THREE.SphereGeometry(0.18, 20, 12), new THREE.MeshStandardMaterial({ color: 0x9e625f, roughness: 0.7 }));
    lip.position.set(0, -0.39, 0.56); lip.scale.set(0.78, 0.25, 0.16); this.head.add(lip);
    const torso = new THREE.Mesh(new THREE.SphereGeometry(0.75, 32, 24), new THREE.MeshStandardMaterial({ color: 0x383038, roughness: 0.82 }));
    torso.position.set(0, -1.18, -0.08); torso.scale.set(0.95, 0.74, 0.54); this.body = torso; figure.add(torso);
    const collar = new THREE.Mesh(new THREE.TorusGeometry(0.46, 0.055, 12, 48), new THREE.MeshStandardMaterial({ color: 0xc49a60, metalness: 0.55, roughness: 0.42 }));
    collar.position.set(0, -0.75, 0.18); collar.rotation.x = 0.25; figure.add(collar);
    const halo = new THREE.Mesh(new THREE.TorusGeometry(0.58, 0.025, 12, 64), new THREE.MeshStandardMaterial({ color: 0xd6ad6a, emissive: 0x644425, metalness: 0.72, roughness: 0.3 }));
    halo.position.set(0, 0.91, -0.16); halo.rotation.x = 0.72; this.halo = halo; figure.add(halo);
    const star = new THREE.Mesh(new THREE.OctahedronGeometry(0.1, 0), new THREE.MeshStandardMaterial({ color: 0xf1d39a, emissive: 0x60421f, metalness: 0.55 }));
    star.position.set(0.59, 1.14, -0.08); figure.add(star);
    const arm = new THREE.Group(); arm.position.set(0.73, -1.03, 0.02);
    const sleeve = new THREE.Mesh(new THREE.SphereGeometry(0.25, 20, 16), new THREE.MeshStandardMaterial({ color: 0x493741, roughness: 0.74 })); sleeve.scale.set(0.55, 1.4, 0.62); arm.add(sleeve);
    arm.rotation.z = -0.28; this.arm = arm; figure.add(arm);
    figure.position.y = 0.03; this.scene.add(figure);
  }

  private observeSize(): void {
    const resize = (): void => {
      const rect = this.host.getBoundingClientRect(); const width = Math.max(1, rect.width); const height = Math.max(1, rect.height);
      this.canvas.width = Math.floor(width * Math.min(window.devicePixelRatio || 1, 2)); this.canvas.height = Math.floor(height * Math.min(window.devicePixelRatio || 1, 2));
      if (this.renderer) { this.renderer.setSize(width, height, false); this.camera.aspect = width / height; this.camera.updateProjectionMatrix(); }
    };
    resize(); if (typeof ResizeObserver !== "undefined") { this.observer = new ResizeObserver(resize); this.observer.observe(this.host); }
  }

  private animate = (): void => {
    if (!this.renderer) return;
    const delta = Math.min(this.clock.getDelta(), 0.05); const time = this.clock.elapsedTime;
    if (this.head) {
      this.head.position.y = Math.sin(time * 1.25) * 0.035;
      const targetX = this.command.look_at === "screen" ? -0.12 : this.command.look_at === "left" ? -0.18 : this.command.look_at === "right" ? 0.18 : 0;
      this.head.rotation.y += (targetX - this.head.rotation.y) * 0.035;
      const gesture = this.command.gesture.toLowerCase();
      this.head.rotation.x = gesture === "nod" ? Math.sin(time * 7) * 0.09 * this.command.intensity : gesture === "bow" ? 0.2 + Math.sin(time * 1.2) * 0.025 : gesture === "laugh" ? Math.sin(time * 9) * 0.045 : Math.sin(time * 0.7) * 0.025;
      this.head.rotation.z = gesture === "shrug" ? Math.sin(time * 2.1) * 0.045 : 0;
    }
    const blinkPhase = (time + 0.8) % 4.4; const blink = blinkPhase > 4.08 ? Math.sin(((blinkPhase - 4.08) / 0.32) * Math.PI) : 0;
    for (const [eye, index] of [[this.leftEye, 0], [this.rightEye, 1]] as const) if (eye) {
      const wink = this.command.gesture.toLowerCase() === "wink" && index === 0 ? 0.88 : 0;
      eye.scale.y = Math.max(0.08, 1 - blink * 0.9 - wink - (this.command.emotion === "sleepy" ? 0.23 : 0));
    }
    const gaze = this.command.look_at === "screen" ? -0.035 : this.command.look_at === "left" ? -0.052 : this.command.look_at === "right" ? 0.052 : 0;
    if (this.leftPupil) this.leftPupil.position.x = gaze; if (this.rightPupil) this.rightPupil.position.x = gaze;
    const surprised = this.command.emotion === "surprised";
    if (this.mouth) { this.mouth.scale.x = surprised ? 0.12 : this.command.emotion === "happy" || this.command.emotion === "amused" ? 0.2 : 0.16; this.mouth.scale.y = (surprised ? 0.09 : 0.035) + this.mouthOpen * 0.2; }
    const browDrop = this.command.emotion === "annoyed" ? -0.045 : this.command.emotion === "surprised" ? 0.045 : this.command.emotion === "sleepy" ? -0.04 : 0;
    if (this.leftBrow) { this.leftBrow.position.y = 0.22 + browDrop; this.leftBrow.rotation.z = this.command.emotion === "thinking" ? -0.24 : this.command.emotion === "annoyed" ? 0.18 : -0.08; }
    if (this.rightBrow) { this.rightBrow.position.y = 0.22 + browDrop; this.rightBrow.rotation.z = this.command.emotion === "thinking" ? 0.08 : this.command.emotion === "annoyed" ? -0.18 : 0.08; }
    if (this.body) this.body.scale.y = 0.74 + Math.sin(time * 1.25) * 0.025;
    if (this.halo) this.halo.rotation.z = Math.sin(time * 0.45) * 0.12;
    if (this.arm) { const gesture = this.command.gesture.toLowerCase(); this.arm.rotation.z = gesture === "wave" || gesture === "cheer" ? -0.5 + Math.sin(time * 5) * 0.38 : gesture === "shrug" ? -0.85 : -0.28; }
    this.renderer.render(this.scene, this.camera); this.frame = requestAnimationFrame(this.animate); void delta;
  };

  private animateFallback = (): void => {
    const ctx = this.context2d; if (!ctx) return;
    const width = this.canvas.width; const height = this.canvas.height; const scale = Math.min(width, height) / 360;
    const time = performance.now() / 1000; ctx.clearRect(0, 0, width, height); ctx.save(); ctx.translate(width / 2, height / 2); ctx.scale(scale, scale);
    const glow = ctx.createRadialGradient(0, -20, 10, 0, 10, 155); glow.addColorStop(0, "rgba(211,166,97,.14)"); glow.addColorStop(1, "rgba(211,166,97,0)"); ctx.fillStyle = glow; ctx.fillRect(-170, -180, 340, 350);
    ctx.strokeStyle = "rgba(218,184,125,.8)"; ctx.lineWidth = 2; ctx.beginPath(); ctx.ellipse(0, -110 + Math.sin(time * .5) * 3, 90, 21, -.1, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = "#40363e"; ctx.beginPath(); ctx.ellipse(0, 111, 77, 58, 0, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = emotionTint[this.command.emotion]; ctx.beginPath(); ctx.ellipse(0, -16 + Math.sin(time * 1.2) * 3, 80, 92, 0, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = "#392f39"; ctx.beginPath(); ctx.ellipse(0, -63, 77, 47, 0, Math.PI, Math.PI * 2); ctx.fill();
    const blink = Math.sin(time * .7) > .994 ? .2 : 1; ctx.fillStyle = "#fff4e8"; for (const x of [-27, 27]) { ctx.beginPath(); ctx.ellipse(x, -25, 10, 11 * blink, 0, 0, Math.PI * 2); ctx.fill(); ctx.fillStyle = "#342d38"; ctx.beginPath(); ctx.arc(x + (this.command.look_at === "screen" ? -2 : 0), -24, 4.7, 0, Math.PI * 2); ctx.fill(); ctx.fillStyle = "#fff4e8"; }
    ctx.fillStyle = "#683d46"; ctx.beginPath(); ctx.ellipse(0, 23, 14, 3 + this.mouthOpen * 15, 0, 0, Math.PI * 2); ctx.fill();
    ctx.restore(); this.frame = requestAnimationFrame(this.animateFallback);
  };

  dispose(): void {
    cancelAnimationFrame(this.frame); this.observer?.disconnect();
    if (this.renderer) {
      this.scene.traverse(object => { if (object instanceof THREE.Mesh) { object.geometry.dispose(); const materials = Array.isArray(object.material) ? object.material : [object.material]; for (const material of materials) material.dispose(); } });
      this.renderer.dispose(); this.renderer.forceContextLoss(); this.renderer = null;
    }
    this.canvas.remove();
  }
}
