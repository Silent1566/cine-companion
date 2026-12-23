export interface TranscribeHandler { (blob: Blob, filename?: string): Promise<{ text: string }> }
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

export class SpeechInput {
  private recognition: Recognition | null = null; private recorder: MediaRecorder | null = null; private stream: MediaStream | null = null;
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

  async recordWithBackend(transcribe: TranscribeHandler): Promise<string> {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") throw new Error("当前浏览器不支持录音上传");
    this.cancelRecording(); this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "audio/webm";
    const chunks: BlobPart[] = []; const recorder = new MediaRecorder(this.stream, { mimeType }); this.recorder = recorder;
    return new Promise<string>((resolve, reject) => {
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data); };
      recorder.onerror = () => { this.releaseStream(); reject(new Error("录音失败，请重试")); };
      recorder.onstop = async () => {
        const blob = new Blob(chunks, { type: mimeType }); this.releaseStream();
        try { resolve((await transcribe(blob, "recording.webm")).text); } catch (error) { reject(error); }
      };
      recorder.start();
    });
  }

  stopRecording(): void { if (this.recorder?.state === "recording") this.recorder.stop(); }
  cancelRecording(): void {
    if (this.recorder?.state === "recording") { this.recorder.onstop = null; this.recorder.stop(); }
    this.recorder = null; this.releaseStream();
  }
  private releaseStream(): void { this.stream?.getTracks().forEach(track => track.stop()); this.stream = null; this.recorder = null; }
}
