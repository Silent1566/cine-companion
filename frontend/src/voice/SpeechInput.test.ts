import { afterEach, describe, expect, it, vi } from "vitest";
import { audioBufferToWav, SpeechInput } from "./SpeechInput";

afterEach(() => vi.unstubAllGlobals());

describe("audioBufferToWav", () => {
  it("mixes channels, resamples to 16 kHz and emits PCM 16-bit RIFF WAV", () => {
    const buffer = {
      sampleRate: 8_000,
      length: 4,
      numberOfChannels: 2,
      getChannelData(channel: number) {
        return channel === 0 ? new Float32Array([-1, -0.5, 0.5, 1]) : new Float32Array(4);
      },
    };

    const wav = new DataView(audioBufferToWav(buffer, 16_000));
    expect(String.fromCharCode(wav.getUint8(0), wav.getUint8(1), wav.getUint8(2), wav.getUint8(3))).toBe("RIFF");
    expect(String.fromCharCode(wav.getUint8(8), wav.getUint8(9), wav.getUint8(10), wav.getUint8(11))).toBe("WAVE");
    expect(wav.getUint16(20, true)).toBe(1);
    expect(wav.getUint16(22, true)).toBe(1);
    expect(wav.getUint32(24, true)).toBe(16_000);
    expect(wav.getUint16(34, true)).toBe(16);
    expect(wav.getUint32(40, true)).toBe(16);
    expect(Array.from({ length: 8 }, (_, i) => wav.getInt16(44 + i * 2, true))).toEqual([-16384, -12288, -8192, 0, 8192, 12288, 16384, 16384]);
  });

  it("downsamples 48 kHz to 16 kHz and clips signed samples", () => {
    const wav = new DataView(audioBufferToWav({
      sampleRate: 48_000, length: 9, numberOfChannels: 1,
      getChannelData: () => new Float32Array([-2, -2, -2, 0.5, 0.5, 0.5, 2, 2, 2]),
    }));
    expect(wav.byteLength).toBe(50);
    expect(wav.getUint32(24, true)).toBe(16_000);
    expect([44, 46, 48].map(offset => wav.getInt16(offset, true))).toEqual([-32768, 16384, 32767]);
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(done => { resolve = done; });
  return { promise, resolve };
}

const decoded = { sampleRate: 16_000, length: 2, numberOfChannels: 1, getChannelData: () => new Float32Array([0, 0.5]) };

function browser() {
  const track = { stop: vi.fn() };
  const stream = { getTracks: () => [track] };
  const getUserMedia = vi.fn(async () => stream);
  const construct = vi.fn();
  const start = vi.fn();
  const stop = vi.fn();
  const recorders: Recorder[] = [];
  class Recorder {
    state: RecordingState = "inactive";
    ondataavailable: ((event: { data: Blob }) => void) | null = null;
    onerror: (() => void) | null = null;
    onstop: (() => void) | null = null;
    constructor() { construct(); recorders.push(this); }
    static isTypeSupported() { return true; }
    start() { start(); this.state = "recording"; }
    stop() {
      stop(); this.state = "inactive";
      this.ondataavailable?.({ data: new Blob([new Uint8Array([7])]) });
      this.onstop?.();
    }
  }
  const close = vi.fn(async () => undefined);
  const decodeAudioData = vi.fn(async (_bytes: ArrayBuffer) => decoded);
  class Context { close = close; decodeAudioData = decodeAudioData; }
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  vi.stubGlobal("MediaRecorder", Recorder);
  vi.stubGlobal("window", { AudioContext: Context });
  const upload = vi.fn(async (_blob: Blob, _name?: string) => ({ text: "合成测试" }));
  return { input: new SpeechInput(), track, stream, getUserMedia, construct, start, stop, recorders, close, decodeAudioData, upload };
}

describe("SpeechInput recording sessions", () => {
  it("stops the microphone and closes the decoder before uploading actual PCM", async () => {
    const { input, track, decodeAudioData, close, upload } = browser();
    const result = input.recordWithBackend(upload, "wav");
    await Promise.resolve();
    input.stopRecording();
    input.stopRecording();
    await expect(result).resolves.toBe("合成测试");
    expect(track.stop).toHaveBeenCalledOnce();
    expect(track.stop).toHaveBeenCalledBefore(decodeAudioData);
    expect(new Uint8Array(decodeAudioData.mock.calls[0][0])).toEqual(new Uint8Array([7]));
    expect(close).toHaveBeenCalledOnce();
    expect(close).toHaveBeenCalledBefore(upload);
    expect(upload).toHaveBeenCalledOnce();
    const [blob, filename] = upload.mock.calls[0];
    expect(filename).toBe("recording.wav");
    expect(blob.type).toBe("audio/wav");
    const wav = new DataView(await blob.arrayBuffer());
    expect(wav.getUint32(40, true)).toBe(4);
    expect(wav.getInt16(46, true)).toBe(16384);
  });

  it("sends the unmodified WebM by default after releasing the microphone", async () => {
    const { input, track, decodeAudioData, upload } = browser();
    const pending = input.recordWithBackend(upload);
    await Promise.resolve();
    input.stopRecording();
    await expect(pending).resolves.toBe("合成测试");
    expect(track.stop).toHaveBeenCalledBefore(upload);
    expect(decodeAudioData).not.toHaveBeenCalled();
    const [blob, filename] = upload.mock.calls[0];
    expect(filename).toBe("recording.webm");
    expect(blob.type).toContain("audio/webm");
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(new Uint8Array([7]));
  });

  it("stops tracks before the browser queues final data, then uploads that data only once", async () => {
    const { input, recorders, track, upload } = browser();
    const pending = input.recordWithBackend(upload);
    await Promise.resolve();
    const recorder = recorders[0];
    vi.spyOn(recorder, "stop").mockImplementation(() => { recorder.state = "inactive"; });
    const stopped = recorder.onstop;
    input.stopRecording();
    expect(track.stop).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
    recorder.ondataavailable?.({ data: new Blob(["final"]) });
    stopped?.();
    stopped?.();
    await expect(pending).resolves.toBe("合成测试");
    expect(await upload.mock.calls[0][0].text()).toBe("final");
    expect(upload).toHaveBeenCalledOnce();
    expect(track.stop).toHaveBeenCalledOnce();
  });

  it("does not upload an empty recording", async () => {
    const { input, recorders, upload, track } = browser();
    const pending = input.recordWithBackend(upload);
    await Promise.resolve();
    recorders[0].state = "inactive";
    recorders[0].onstop?.();
    await expect(pending).rejects.toThrow();
    expect(upload).not.toHaveBeenCalled();
    expect(track.stop).toHaveBeenCalledOnce();
  });

  it.each(["stopRecording", "cancelRecording"] as const)("%s while awaiting permission retires late streams", async action => {
    const { input, track, getUserMedia, stream, start, upload } = browser();
    const permission = deferred<typeof stream>();
    getUserMedia.mockReturnValueOnce(permission.promise);
    const pending = input.recordWithBackend(upload);
    input[action]();
    permission.resolve(stream);
    await Promise.resolve();
    expect(start).not.toHaveBeenCalled();
    await expect(pending).rejects.toThrow("录音已取消");
    expect(track.stop).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
  });

  it("ignores queued stop events after cancellation", async () => {
    const { input, track, recorders, upload } = browser();
    const pending = input.recordWithBackend(upload);
    await Promise.resolve();
    const staleStop = recorders[0].onstop;
    input.cancelRecording();
    input.cancelRecording();
    staleStop?.();
    await expect(pending).rejects.toThrow("录音已取消");
    expect(track.stop).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
  });

  it.each(["construct", "start", "stop"] as const)("cleans up on recorder %s failure", async stage => {
    const session = browser();
    const { input, upload, track } = session;
    session[stage].mockImplementationOnce(() => { throw new Error("unavailable"); });
    const result = input.recordWithBackend(upload);
    const rejected = expect(result).rejects.toThrow();
    await Promise.resolve();
    if (stage === "stop") input.stopRecording();
    await rejected;
    expect(track.stop).toHaveBeenCalledOnce();
    input.cancelRecording();
    expect(track.stop).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
  });

  it("does not send the final data or stop event following recorder error", async () => {
    const { input, recorders, upload, track } = browser();
    const result = input.recordWithBackend(upload);
    await Promise.resolve();
    const recorder = recorders[0];
    recorder.onerror?.();
    recorder.ondataavailable?.({ data: new Blob(["partial"]) });
    recorder.onstop?.();
    await expect(result).rejects.toThrow("录音失败");
    expect(track.stop).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
  });

  it("cancels in-flight decoding without uploading or stopping a new recording", async () => {
    const { input, getUserMedia, decodeAudioData, close, upload, track } = browser();
    const started = deferred<void>();
    const decoding = deferred<typeof decoded>();
    decodeAudioData.mockImplementationOnce(() => { started.resolve(); return decoding.promise; });
    const old = input.recordWithBackend(upload, "wav");
    await Promise.resolve();
    input.stopRecording();
    await started.promise;
    input.cancelRecording();
    await expect(old).rejects.toThrow("录音已取消");
    const nextTrack = { stop: vi.fn() };
    getUserMedia.mockResolvedValueOnce({ getTracks: () => [nextTrack] });
    const next = input.recordWithBackend(upload);
    await Promise.resolve();
    decoding.resolve(decoded);
    await new Promise(done => setTimeout(done, 0));
    expect(track.stop).toHaveBeenCalledOnce();
    expect(close).toHaveBeenCalledOnce();
    expect(upload).not.toHaveBeenCalled();
    expect(nextTrack.stop).not.toHaveBeenCalled();
    input.stopRecording();
    await expect(next).resolves.toBe("合成测试");
    expect(nextTrack.stop).toHaveBeenCalledOnce();
  });

  it("retires pending permission immediately, even if the browser never answers", async () => {
    const { input, getUserMedia, stream, upload } = browser();
    const permission = deferred<typeof stream>();
    getUserMedia.mockReturnValueOnce(permission.promise);
    const result = input.recordWithBackend(upload);
    input.stopRecording();
    const answer = await Promise.race([result.catch(error => error.message), new Promise(done => setTimeout(done, 0))]);
    expect(answer).toBe("录音已取消");
    expect(upload).not.toHaveBeenCalled();
  });

  it("ignores a late upload result and leaves the next session cancellable", async () => {
    const { input, getUserMedia, upload } = browser();
    const response = deferred<{ text: string }>();
    upload.mockReturnValueOnce(response.promise);
    const old = input.recordWithBackend(upload);
    await Promise.resolve();
    input.stopRecording();
    const track = { stop: vi.fn() };
    getUserMedia.mockResolvedValueOnce({ getTracks: () => [track] });
    const next = input.recordWithBackend(upload);
    await expect(old).rejects.toThrow("录音已取消");
    response.resolve({ text: "迟到的回答" });
    await Promise.resolve();
    expect(track.stop).not.toHaveBeenCalled();
    input.cancelRecording();
    await expect(next).rejects.toThrow("录音已取消");
    expect(track.stop).toHaveBeenCalledOnce();
  });

  it.each(["decodeAudioData", "upload"] as const)("releases resources on %s rejection", async stage => {
    const session = browser();
    session[stage].mockRejectedValueOnce(new Error("failed"));
    const pending = session.input.recordWithBackend(session.upload, "wav");
    await Promise.resolve();
    session.input.stopRecording();
    await expect(pending).rejects.toThrow("failed");
    expect(session.close).toHaveBeenCalledOnce();
    expect(session.track.stop).toHaveBeenCalledOnce();
    expect(session.upload).toHaveBeenCalledTimes(stage === "upload" ? 1 : 0);
  });
});
