export interface SpeechTriggerConfig {
  threshold: number;
  debounceMs: number;
  cooldownMs: number;
}

export const DEFAULT_VAD_CONFIG: SpeechTriggerConfig = {
  threshold: 0.055,
  debounceMs: 160,
  cooldownMs: 900,
};

export interface SpeechTriggerState {
  speechStartedAt: number | null;
  latchedUntil: number;
}

export function initialSpeechTriggerState(): SpeechTriggerState {
  return { speechStartedAt: null, latchedUntil: -Infinity };
}

export interface SpeechTriggerStep {
  state: SpeechTriggerState;
  triggered: boolean;
}

/** Pure debounce/cooldown state machine for sustained above-threshold speech. */
export function advanceSpeechTrigger(
  state: SpeechTriggerState,
  level: number,
  nowMs: number,
  config: SpeechTriggerConfig = DEFAULT_VAD_CONFIG,
): SpeechTriggerStep {
  const threshold = finiteNonNegative(config.threshold, DEFAULT_VAD_CONFIG.threshold);
  const debounceMs = finiteNonNegative(config.debounceMs, DEFAULT_VAD_CONFIG.debounceMs);
  const cooldownMs = finiteNonNegative(config.cooldownMs, DEFAULT_VAD_CONFIG.cooldownMs);
  if (Number.isFinite(level) && level >= threshold) {
    const startedAt = state.speechStartedAt ?? nowMs;
    if (nowMs >= state.latchedUntil && nowMs - startedAt >= debounceMs) {
      return {
        state: { speechStartedAt: startedAt, latchedUntil: nowMs + cooldownMs },
        triggered: true,
      };
    }
    return {
      state: { speechStartedAt: startedAt, latchedUntil: state.latchedUntil },
      triggered: false,
    };
  }
  return {
    state: { speechStartedAt: null, latchedUntil: state.latchedUntil },
    triggered: false,
  };
}

function finiteNonNegative(value: number | undefined, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : fallback;
}

/** Root-mean-square amplitude for time-domain samples in [-1, 1]. */
export function computeRms(samples: ArrayLike<number>): number {
  if (!samples || samples.length === 0) return 0;
  let sum = 0;
  let count = 0;
  for (let index = 0; index < samples.length; index += 1) {
    const value = samples[index];
    if (!Number.isFinite(value)) continue;
    sum += value * value;
    count += 1;
  }
  return count > 0 ? Math.sqrt(sum / count) : 0;
}

export interface VadMonitorOptions extends Partial<SpeechTriggerConfig> {
  onSpeechStart: () => void;
  onLevel?: (rms: number) => void;
  fftSize?: number;
}

type AudioContextConstructor = new (contextOptions?: AudioContextOptions) => AudioContext;
type AudioContextWindow = { AudioContext?: AudioContextConstructor; webkitAudioContext?: AudioContextConstructor };
type TimeDomainSamples = ReturnType<typeof createTimeDomainSamples>;

function createTimeDomainSamples(length: number) {
  return new Float32Array(length);
}

function getAudioContextConstructor(): AudioContextConstructor | null {
  if (typeof window === "undefined") return null;
  const scope = window as unknown as AudioContextWindow;
  return scope.AudioContext ?? scope.webkitAudioContext ?? null;
}

function stopStreamTracks(stream: MediaStream | null): void {
  if (!stream) return;
  try {
    stream.getTracks().forEach(track => {
      try { track.stop(); } catch { /* track may already be stopped */ }
    });
  } catch { /* mock or legacy MediaStream */ }
}

function closeAudioContext(context: AudioContext | null): void {
  if (!context || context.state === "closed") return;
  try {
    const closing = context.close();
    if (closing && typeof closing.catch === "function") closing.catch(() => undefined);
  } catch { /* browser may reject closing an interrupted context */ }
}

function normalizeFftSize(value: number | undefined): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return 1024;
  const target = Math.max(32, Math.min(32768, Math.round(value)));
  let powerOfTwo = 32;
  while (powerOfTwo < target) powerOfTwo *= 2;
  return Math.min(powerOfTwo, 32768);
}

/**
 * Microphone voice-energy monitor built on Web Audio AnalyserNode.
 * It only listens locally; no audio samples leave the device.
 */
export class VadMonitor {
  private readonly onSpeechStart: () => void;
  private readonly onLevel?: (rms: number) => void;
  private readonly threshold: number;
  private readonly debounceMs: number;
  private readonly cooldownMs: number;
  private readonly fftSize: number;
  private running = false;
  private generation = 0;
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private analyser: AnalyserNode | null = null;
  private samples: TimeDomainSamples | null = null;
  private frameId: number | null = null;
  private timerId: ReturnType<typeof setInterval> | null = null;
  private triggerState = initialSpeechTriggerState();

  constructor(options: VadMonitorOptions) {
    this.onSpeechStart = options.onSpeechStart;
    this.onLevel = options.onLevel;
    this.threshold = finiteNonNegative(options.threshold, DEFAULT_VAD_CONFIG.threshold);
    this.debounceMs = finiteNonNegative(options.debounceMs, DEFAULT_VAD_CONFIG.debounceMs);
    this.cooldownMs = finiteNonNegative(options.cooldownMs, DEFAULT_VAD_CONFIG.cooldownMs);
    this.fftSize = normalizeFftSize(options.fftSize);
  }

  static isSupported(): boolean {
    return typeof navigator !== "undefined"
      && typeof navigator.mediaDevices?.getUserMedia === "function"
      && Boolean(getAudioContextConstructor());
  }

  async start(): Promise<void> {
    if (this.running) return;
    if (!VadMonitor.isSupported()) throw new Error("当前浏览器或 WebView 不支持实时语音检测。");
    const generation = ++this.generation;
    this.running = true;
    let stream: MediaStream | null = null;
    let context: AudioContext | null = null;
    let source: MediaStreamAudioSourceNode | null = null;
    let analyser: AnalyserNode | null = null;
    const releasePartial = (): void => {
      try { source?.disconnect(); } catch { /* already disconnected */ }
      try { analyser?.disconnect(); } catch { /* already disconnected */ }
      stopStreamTracks(stream);
      closeAudioContext(context);
    };
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (generation !== this.generation) { stopStreamTracks(stream); return; }
      const ContextConstructor = getAudioContextConstructor();
      if (!ContextConstructor) throw new Error("当前浏览器或 WebView 不支持实时语音检测。");
      context = new ContextConstructor();
      if (generation !== this.generation) { releasePartial(); return; }
      source = context.createMediaStreamSource(stream);
      analyser = context.createAnalyser();
      analyser.fftSize = this.fftSize;
      analyser.smoothingTimeConstant = 0.2;
      source.connect(analyser);
      if (generation !== this.generation) { releasePartial(); return; }
      this.stream = stream;
      this.context = context;
      this.source = source;
      this.analyser = analyser;
      this.samples = createTimeDomainSamples(analyser.fftSize);
      this.triggerState = initialSpeechTriggerState();
      this.schedule();
    } catch (error) {
      releasePartial();
      if (generation === this.generation) {
        this.running = false;
        this.generation += 1;
        this.clearResources();
      }
      throw error;
    }
  }

  stop(): void {
    this.generation += 1;
    this.running = false;
    this.triggerState = initialSpeechTriggerState();
    if (this.frameId !== null) {
      if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(this.frameId);
      this.frameId = null;
    }
    if (this.timerId !== null) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
    this.clearResources();
  }

  private clearResources(): void {
    const source = this.source;
    const analyser = this.analyser;
    const stream = this.stream;
    const context = this.context;
    this.source = null;
    this.analyser = null;
    this.stream = null;
    this.context = null;
    this.samples = null;
    try { source?.disconnect(); } catch { /* already disconnected */ }
    try { analyser?.disconnect(); } catch { /* already disconnected */ }
    stopStreamTracks(stream);
    closeAudioContext(context);
  }

  private schedule(): void {
    if (typeof requestAnimationFrame === "function") {
      this.frameId = requestAnimationFrame(this.tick);
      return;
    }
    this.timerId = setInterval(() => this.tick(), 32);
  }

  private tick = (timestamp?: number): void => {
    this.frameId = null;
    if (!this.running) return;
    this.sample(timestamp);
    if (this.running && typeof requestAnimationFrame === "function") {
      this.frameId = requestAnimationFrame(this.tick);
    }
  };

  private sample(timestamp?: number): void {
    const analyser = this.analyser;
    const samples = this.samples;
    if (!analyser || !samples) return;
    analyser.getFloatTimeDomainData(samples);
    const level = computeRms(samples);
    this.onLevel?.(level);
    const nowMs = typeof timestamp === "number" && Number.isFinite(timestamp)
      ? timestamp
      : typeof performance !== "undefined" ? performance.now() : Date.now();
    const step = advanceSpeechTrigger(this.triggerState, level, nowMs, {
      threshold: this.threshold,
      debounceMs: this.debounceMs,
      cooldownMs: this.cooldownMs,
    });
    this.triggerState = step.state;
    if (step.triggered) {
      try { this.onSpeechStart(); } catch { /* monitor must keep sampling if a callback fails */ }
    }
  }
}
