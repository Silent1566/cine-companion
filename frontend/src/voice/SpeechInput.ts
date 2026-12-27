export interface TranscribeHandler { (blob: Blob, filename?: string): Promise<{ text: string }> }
export type RecordingMode = "webm" | "wav";
interface SpeechAlternative { transcript: string }
interface SpeechResult extends ArrayLike<SpeechAlternative> { isFinal: boolean }
interface SpeechResultEvent extends Event { resultIndex: number; results: ArrayLike<SpeechResult> }
interface SpeechErrorEvent extends Event { error: string; message?: string }
interface Recognition extends EventTarget {
  lang: string; continuous: boolean; interimResults: boolean;
  onresult: ((event: SpeechResultEvent) => void) | null; onerror: ((event: SpeechErrorEvent) => void) | null;
  onend: (() => void) | null; start(): void; stop(): void; abort(): void;
}
type RecognitionConstructor = new () => Recognition;
type SpeechWindow = Window & { SpeechRecognition?: RecognitionConstructor; webkitSpeechRecognition?: RecognitionConstructor };
type DecodeAudioContext = Pick<AudioContext, "decodeAudioData" | "close">;
type DecodeAudioContextConstructor = new () => DecodeAudioContext;
type DecodeWindow = Window & { AudioContext?: DecodeAudioContextConstructor; webkitAudioContext?: DecodeAudioContextConstructor };

export function audioBufferToWav(buffer: Pick<AudioBuffer, "sampleRate" | "length" | "numberOfChannels" | "getChannelData">, targetRate = 16_000): ArrayBuffer {
  if (!Number.isFinite(targetRate) || targetRate <= 0 || buffer.length <= 0 || buffer.numberOfChannels <= 0) throw new Error("录音没有可转写的音频");
  const ratio = buffer.sampleRate / targetRate;
  const outputLength = Math.max(1, Math.ceil(buffer.length / ratio));
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, channel) => buffer.getChannelData(channel));
  const pcm = new DataView(new ArrayBuffer(44 + outputLength * 2));
  const ascii = (offset: number, value: string) => { for (let i = 0; i < value.length; i += 1) pcm.setUint8(offset + i, value.charCodeAt(i)); };
  ascii(0, "RIFF"); pcm.setUint32(4, 36 + outputLength * 2, true); ascii(8, "WAVE"); ascii(12, "fmt ");
  pcm.setUint32(16, 16, true); pcm.setUint16(20, 1, true); pcm.setUint16(22, 1, true);
  pcm.setUint32(24, targetRate, true); pcm.setUint32(28, targetRate * 2, true);
  pcm.setUint16(32, 2, true); pcm.setUint16(34, 16, true); ascii(36, "data"); pcm.setUint32(40, outputLength * 2, true);
  for (let i = 0; i < outputLength; i += 1) {
    const position = i * ratio; const left = Math.floor(position); const right = Math.min(left + 1, buffer.length - 1); const fraction = position - left;
    let sample = 0;
    for (const data of channels) sample += (data[left] * (1 - fraction) + data[right] * fraction) / channels.length;
    const clamped = Math.max(-1, Math.min(1, sample)); pcm.setInt16(44 + i * 2, clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767), true);
  }
  return pcm.buffer;
}

export class SpeechInput {
  private recognition: Recognition | null = null; private recorder: MediaRecorder | null = null; private stream: MediaStream | null = null;
  private rejectRecording: ((reason: Error) => void) | null = null;
  private recordingGeneration = 0;
  static isSpeechRecognitionAvailable(): boolean {
    if (typeof window === "undefined") return false; const candidate = window as SpeechWindow;
    return Boolean(candidate.SpeechRecognition ?? candidate.webkitSpeechRecognition);
  }

  start(onText: (text: string) => void, onError: (message: string) => void = () => undefined): boolean {
    const candidate = window as SpeechWindow; const Constructor = candidate.SpeechRecognition ?? candidate.webkitSpeechRecognition;
    if (!Constructor) return false;
    this.stop(); const recognition = new Constructor(); this.recognition = recognition;
    recognition.lang = "zh-CN"; recognition.continuous = false; recognition.interimResults = true;
    recognition.onresult = event => {
      let text = ""; for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index]; if (result?.isFinal && result[0]?.transcript) text += result[0].transcript;
      }
      if (text.trim()) onText(text.trim());
    };
    recognition.onerror = event => onError(event.message ?? `语音识别暂不可用（${event.error}）`);
    try { recognition.start(); return true; } catch { onError("麦克风未能启动，请检查浏览器权限"); return false; }
  }

  stop(): void { if (this.recognition) { this.recognition.onresult = null; this.recognition.onerror = null; try { this.recognition.stop(); } catch { /* already stopped */ } this.recognition = null; } }

  async recordWithBackend(transcribe: TranscribeHandler, mode: RecordingMode = "webm"): Promise<string> {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") throw new Error("当前浏览器不支持录音上传");
    this.cancelRecording();
    const generation = this.recordingGeneration;
    const current = () => this.recordingGeneration === generation;

    return new Promise<string>((resolve, reject) => {
      let decoder: DecodeAudioContext | null = null;
      const closeDecoder = async () => {
        const context = decoder;
        decoder = null;
        await context?.close();
      };

      // Retire the session before stopping anything that can fire another event.
      const finish = () => {
        if (!current()) return false;
        this.recordingGeneration += 1;
        this.rejectRecording = null;
        const recorder = this.recorder;
        this.recorder = null;
        if (recorder) {
          recorder.ondataavailable = recorder.onerror = recorder.onstop = null;
          if (this.stream && recorder.state !== "inactive") {
            try { recorder.stop(); } catch { /* still release every track */ }
          }
        }
        this.releaseStream();
        if (decoder) void closeDecoder().catch(() => undefined);
        return true;
      };
      const fail = (error: unknown) => { if (finish()) reject(error); };
      this.rejectRecording = fail;

      const start = async () => {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        if (!current()) {
          stream.getTracks().forEach(track => track.stop());
          return;
        }
        this.stream = stream;
        const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "audio/webm";
        const recorder = new MediaRecorder(stream, { mimeType });
        this.recorder = recorder;
        const chunks: BlobPart[] = [];
        recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
        recorder.onerror = () => fail(new Error("录音失败，请重试"));
        recorder.onstop = async () => {
          if (!current() || !recorder.onstop) return;
          recorder.onstop = null;
          this.releaseStream();
          try {
            if (!chunks.length) throw new Error("录音没有可转写的音频");
            let blob = new Blob(chunks, { type: mimeType });
            if (mode === "wav") {
              const scope = window as DecodeWindow;
              const Context = scope.AudioContext ?? scope.webkitAudioContext;
              if (!Context) throw new Error("当前浏览器不支持离线录音转码");
              const bytes = await blob.arrayBuffer();
              if (!current()) return;
              decoder = new Context();
              const decoded = await decoder.decodeAudioData(bytes);
              if (!current()) return;
              await closeDecoder();
              if (!current()) return;
              blob = new Blob([audioBufferToWav(decoded)], { type: "audio/wav" });
            }
            const { text } = await transcribe(blob, `recording.${mode}`);
            if (finish()) resolve(text);
          } catch (error) { fail(error); }
        };
        try { recorder.start(); } catch { fail(new Error("麦克风未能启动，请检查浏览器权限")); }
      };
      void start().catch(fail);
    });
  }

  stopRecording(): void {
    const recorder = this.recorder;
    if (!recorder) { this.cancelRecording(); return; } // Still awaiting permission.
    if (!this.stream || recorder.state === "inactive") return;
    try { recorder.stop(); } catch {
      this.releaseStream();
      this.rejectRecording?.(new Error("录音失败，请重试"));
      return;
    }
    // The final dataavailable and stop events may be queued for a later task.
    if (this.recorder === recorder) this.releaseStream();
  }

  cancelRecording(): void {
    this.rejectRecording?.(new Error("录音已取消"));
  }

  private releaseStream(): void {
    const stream = this.stream;
    this.stream = null;
    stream?.getTracks().forEach(track => track.stop());
  }
}
