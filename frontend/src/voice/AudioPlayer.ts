export interface VoiceChunk { audio_base64: string; format?: string; seq?: number; text?: string }

export class AudioPlayer {
  private context: AudioContext | null = null; private analyser: AnalyserNode | null = null;
  private queue: VoiceChunk[] = []; private source: AudioBufferSourceNode | null = null;
  private frame = 0; private generation = 0; private disposed = false; private busy = false; private onLevel: (level: number) => void;

  constructor(onLevel: (level: number) => void = () => undefined) { this.onLevel = onLevel; }
  setOnLevel(callback: (level: number) => void): void { this.onLevel = callback; }

  enqueue(chunk: VoiceChunk): void {
    if (this.disposed || !chunk.audio_base64) return; this.queue.push(chunk);
    if (!this.context) {
      const Context = window.AudioContext; this.context = new Context(); this.analyser = this.context.createAnalyser();
      this.analyser.fftSize = 256; this.analyser.smoothingTimeConstant = .58; this.analyser.connect(this.context.destination); this.readLevel();
    }
    if (this.context.state === "suspended") void this.context.resume();
    if (!this.busy) void this.playNext(this.generation);
  }

  private decodeBase64(value: string): ArrayBuffer {
    const binary = atob(value); const data = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) data[index] = binary.charCodeAt(index);
    return data.buffer;
  }

  private async playNext(generation: number): Promise<void> {
    const context = this.context; const analyser = this.analyser;
    if (!context || !analyser || this.disposed || generation !== this.generation) return;
    const chunk = this.queue.shift();
    if (!chunk) { this.source = null; this.busy = false; this.onLevel(0); return; }
    this.busy = true;
    try {
      const buffer = await context.decodeAudioData(this.decodeBase64(chunk.audio_base64));
      if (this.disposed || generation !== this.generation) return;
      const source = context.createBufferSource(); source.buffer = buffer; source.connect(analyser); this.source = source;
      source.onended = () => { if (this.source === source) this.source = null; if (generation === this.generation) { this.busy = false; void this.playNext(generation); } };
      source.start();
    } catch {
      if (generation === this.generation) { this.busy = false; void this.playNext(generation); }
    }
  }

  private readLevel = (): void => {
    if (this.disposed) return;
    if (this.analyser && this.source) {
      const samples = new Float32Array(this.analyser.fftSize); this.analyser.getFloatTimeDomainData(samples);
      let sum = 0; for (const sample of samples) sum += sample * sample;
      this.onLevel(Math.min(1, Math.sqrt(sum / samples.length) * 5.5));
    } else this.onLevel(0);
    this.frame = requestAnimationFrame(this.readLevel);
  };

  interrupt(): void {
    this.generation += 1; this.queue = []; this.busy = false;
    if (this.source) { this.source.onended = null; try { this.source.stop(); } catch { /* it may have ended */ } this.source.disconnect(); this.source = null; }
    this.onLevel(0);
  }

  dispose(): void {
    this.interrupt(); this.disposed = true; cancelAnimationFrame(this.frame); this.analyser?.disconnect();
    if (this.context && this.context.state !== "closed") void this.context.close(); this.context = null; this.analyser = null;
  }
}
