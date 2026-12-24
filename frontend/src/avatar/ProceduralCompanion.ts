import type { AvatarCommand, AvatarEmotion } from "../api/client";
import { getBuiltinMetaByAssetId, resolveBuiltinPortrait, type BuiltinPortraitId } from "./portraitRegistry";

export interface PortraitPoseVars {
  "--look-x": string;
  "--look-y": string;
  "--head-x": string;
  "--head-y": string;
  "--head-rot": string;
  "--body-y": string;
  "--left-lid": number;
  "--right-lid": number;
  "--brow-y": string;
  "--left-brow-rot": string;
  "--right-brow-rot": string;
  "--jaw": number;
  "--mouth-width": number;
  "--mouth-curve": number;
  "--blush": number;
  "--sparkle": number;
  "--ear-tilt": string;
  "--tail-speed": string;
  "--emotion-intensity": number;
}

export interface PortraitPoseOptions {
  blink?: number;
  reducedMotion?: boolean;
}

interface EmotionProfile {
  lidBase: number;
  browY: number;
  leftBrowRot: number;
  rightBrowRot: number;
  mouthWidth: number;
  mouthCurve: number;
  mouthBaseOpen: number;
  blush: number;
  sparkle: number;
  headRot: number;
  headY: number;
  lookY: number;
  earTilt: number;
  tailSpeed: number;
}

const EMOTION_PROFILES: Record<AvatarEmotion, EmotionProfile> = {
  neutral:   { lidBase: 1.0,  browY: 0,    leftBrowRot: 0,    rightBrowRot: 0,    mouthWidth: 1.0,  mouthCurve: 0.25,  mouthBaseOpen: 0.0,  blush: 0.22, sparkle: 0.25, headRot: 0,    headY: 0,    lookY: 0,    earTilt: 0,   tailSpeed: 5.4 },
  happy:     { lidBase: 0.86, browY: -2.2, leftBrowRot: -4,   rightBrowRot: 4,    mouthWidth: 1.18, mouthCurve: 0.92,  mouthBaseOpen: 0.14, blush: 0.56, sparkle: 0.85, headRot: 1.8,  headY: -2.2, lookY: -0.6, earTilt: 6,   tailSpeed: 2.8 },
  amused:    { lidBase: 0.78, browY: -1.4, leftBrowRot: -6,   rightBrowRot: 2.5,  mouthWidth: 1.14, mouthCurve: 0.78,  mouthBaseOpen: 0.1,  blush: 0.44, sparkle: 0.68, headRot: -2.6, headY: -1.2, lookY: 0.4,  earTilt: 4,   tailSpeed: 3.1 },
  surprised: { lidBase: 1.12, browY: -5.2, leftBrowRot: -7,   rightBrowRot: 7,    mouthWidth: 0.68, mouthCurve: -0.1,  mouthBaseOpen: 0.46, blush: 0.3,  sparkle: 0.95, headRot: 0.6,  headY: -3.2, lookY: -1.2, earTilt: 11,  tailSpeed: 2.2 },
  thinking:  { lidBase: 0.92, browY: -0.8, leftBrowRot: 7.5,  rightBrowRot: -2.5, mouthWidth: 0.82, mouthCurve: -0.18, mouthBaseOpen: 0.02, blush: 0.16, sparkle: 0.18, headRot: 3.6,  headY: 0.8,  lookY: -2.6, earTilt: -5,  tailSpeed: 6.4 },
  touched:   { lidBase: 0.88, browY: -2.8, leftBrowRot: 8.5,  rightBrowRot: -8.5, mouthWidth: 0.96, mouthCurve: 0.54,  mouthBaseOpen: 0.06, blush: 0.76, sparkle: 0.92, headRot: -1.9, headY: 1.2,  lookY: 0.8,  earTilt: -3,  tailSpeed: 3.8 },
  annoyed:   { lidBase: 0.76, browY: 3.0,  leftBrowRot: 12.5, rightBrowRot: -12.5,mouthWidth: 0.86, mouthCurve: -0.68, mouthBaseOpen: 0.04, blush: 0.36, sparkle: 0.08, headRot: -3.1, headY: 1.4,  lookY: 0.6,  earTilt: -13, tailSpeed: 2.1 },
  sleepy:    { lidBase: 0.44, browY: 2.0,  leftBrowRot: 5.5,  rightBrowRot: -5.5, mouthWidth: 0.76, mouthCurve: -0.04, mouthBaseOpen: 0.12, blush: 0.28, sparkle: 0.1,  headRot: 4.4,  headY: 3.4,  lookY: 2.2,  earTilt: -9,  tailSpeed: 8.5 },
};

export function clampUnit(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

export function portraitPose(
  command: AvatarCommand,
  mouthOpen: number,
  options: PortraitPoseOptions = {},
): PortraitPoseVars {
  const profile = EMOTION_PROFILES[command.emotion] ?? EMOTION_PROFILES.neutral;
  const intensity = clampUnit(Number.isFinite(command.intensity) ? command.intensity : 0.5);
  const scale = 0.45 + intensity * 0.55;
  const motionScale = options.reducedMotion ? 0.35 : 1;
  const blink = clampUnit(options.blink ?? 0);
  const mouth = clampUnit(mouthOpen);

  const lookKey = (command.look_at || "user").toLowerCase();
  const lookXBase = lookKey === "left" ? -5.6 : lookKey === "right" ? 5.6 : lookKey === "screen" ? -3.4 : 0;
  const lookYBase = lookKey === "screen" ? 1.8 : profile.lookY * scale;
  const headXBase = lookKey === "left" ? -4.2 : lookKey === "right" ? 4.2 : lookKey === "screen" ? -2.4 : 0;

  const gesture = (command.gesture || "none").toLowerCase();
  let gestureHeadRot = 0;
  let gestureHeadY = 0;
  let gestureBodyY = 0;
  let leftWink = 0;
  if (gesture === "nod") { gestureHeadY = 4.2; }
  else if (gesture === "bow") { gestureHeadY = 7.5; gestureBodyY = 3.5; }
  else if (gesture === "laugh") { gestureHeadY = -2.4; gestureHeadRot = -2.4; }
  else if (gesture === "shrug") { gestureHeadRot = 5.2; gestureBodyY = -2.2; }
  else if (gesture === "wave" || gesture === "cheer") { gestureHeadRot = -3.2; gestureBodyY = -3.0; }
  else if (gesture === "wink") { leftWink = 0.88; gestureHeadRot = -2.2; }

  const lidAdjusted = 1 + (profile.lidBase - 1) * scale;
  const leftLid = Number(Math.max(0.06, Math.min(1.15, lidAdjusted - blink * 0.92 - leftWink)).toFixed(3));
  const rightLid = Number(Math.max(0.06, Math.min(1.15, lidAdjusted - blink * 0.92)).toFixed(3));

  const speakingFloor = command.speaking ? 0.14 : 0;
  const jaw = Number(clampUnit(Math.max(profile.mouthBaseOpen * scale, mouth, speakingFloor * (mouth > 0 ? 1 : 0.7))).toFixed(3));

  const headRot = (profile.headRot * scale + gestureHeadRot) * motionScale;
  const headY = (profile.headY * scale + gestureHeadY) * motionScale;
  const bodyY = gestureBodyY * motionScale;

  return {
    "--look-x": `${(lookXBase * motionScale).toFixed(2)}px`,
    "--look-y": `${(lookYBase * motionScale).toFixed(2)}px`,
    "--head-x": `${(headXBase * motionScale).toFixed(2)}px`,
    "--head-y": `${headY.toFixed(2)}px`,
    "--head-rot": `${headRot.toFixed(2)}deg`,
    "--body-y": `${bodyY.toFixed(2)}px`,
    "--left-lid": leftLid,
    "--right-lid": rightLid,
    "--brow-y": `${(profile.browY * scale).toFixed(2)}px`,
    "--left-brow-rot": `${(profile.leftBrowRot * scale).toFixed(2)}deg`,
    "--right-brow-rot": `${(profile.rightBrowRot * scale).toFixed(2)}deg`,
    "--jaw": jaw,
    "--mouth-width": Number((1 + (profile.mouthWidth - 1) * scale).toFixed(3)),
    "--mouth-curve": Number((profile.mouthCurve * scale).toFixed(3)),
    "--blush": Number(clampUnit(profile.blush * scale).toFixed(3)),
    "--sparkle": Number(clampUnit(profile.sparkle * scale).toFixed(3)),
    "--ear-tilt": `${(profile.earTilt * scale).toFixed(2)}deg`,
    "--tail-speed": `${options.reducedMotion ? 0 : profile.tailSpeed}s`,
    "--emotion-intensity": Number(intensity.toFixed(3)),
  };
}

/** Imperative fallback controller for non-React or WebGL-error recovery mounts. */
export class ProceduralCompanion {
  private host: HTMLElement;
  private root: HTMLDivElement;
  private portrait: BuiltinPortraitId;
  private command: AvatarCommand = { emotion: "neutral", intensity: 0.45, gesture: "none", look_at: "user", speaking: false };
  private mouthOpen = 0;
  private disposed = false;

  constructor(host: HTMLElement, assetId?: string | null) {
    this.host = host;
    this.portrait = resolveBuiltinPortrait(assetId);
    const meta = getBuiltinMetaByAssetId(assetId);
    this.root = document.createElement("div");
    this.root.className = "builtin-portrait-fallback-host";
    this.root.dataset.portrait = this.portrait;
    this.root.setAttribute("role", "img");
    this.root.setAttribute("aria-label", meta.ariaLabel);
    this.host.append(this.root);
    this.syncPose();
  }

  setCommand(command: AvatarCommand): void {
    if (this.disposed) return;
    this.command = { ...command, intensity: clampUnit(command.intensity) };
    this.syncPose();
  }

  setMouthOpen(value: number): void {
    if (this.disposed) return;
    this.mouthOpen = clampUnit(value);
    this.syncPose();
  }

  private syncPose(): void {
    const reducedMotion = typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false;
    const pose = portraitPose(this.command, this.mouthOpen, { reducedMotion });
    this.root.dataset.emotion = this.command.emotion;
    this.root.dataset.gesture = this.command.gesture;
    this.root.dataset.speaking = String(Boolean(this.command.speaking));
    for (const [key, value] of Object.entries(pose)) {
      this.root.style.setProperty(key, String(value));
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.root.remove();
  }
}
