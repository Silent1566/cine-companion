import { afterEach, expect, it, vi } from "vitest";
import { AudioPlayer } from "./AudioPlayer";
import { audioBufferToWav } from "./SpeechInput";

afterEach(() => { vi.unstubAllGlobals(); });

function setup() {
  const wav = audioBufferToWav({
    sampleRate: 16_000, length: 3, numberOfChannels: 1,
    getChannelData: () => new Float32Array([-1, 0, 1]),
  });
  const chunk = { format: "wav", audio_base64: btoa(String.fromCharCode(...new Uint8Array(wav))) };
  const analyser = { connect: vi.fn(), disconnect: vi.fn() };
  const source = { start: vi.fn(), stop: vi.fn(), connect: vi.fn(), disconnect: vi.fn() };
  const close = vi.fn();
  const cancelFrame = vi.fn();
  const level = vi.fn();
  const decode = vi.fn(async (_bytes: ArrayBuffer) => ({}));
  class Context {
    createAnalyser() { return analyser; }
    createBufferSource() { return source; }
    decodeAudioData = decode;
    close = close;
  }
  vi.stubGlobal("window", { AudioContext: Context });
  vi.stubGlobal("requestAnimationFrame", () => 17);
  vi.stubGlobal("cancelAnimationFrame", cancelFrame);
  return { player: new AudioPlayer(level), chunk, wav, decode, source, analyser, level, close, cancelFrame };
}

it("plays synthesized PCM, then interrupts the active and queued speech and disposes the audio graph", async () => {
  const { player, chunk, wav, decode, source, analyser, level, close, cancelFrame } = setup();
  player.enqueue(chunk);
  player.enqueue(chunk);
  await Promise.resolve();
  expect(new Uint8Array(decode.mock.calls[0][0])).toEqual(new Uint8Array(wav));
  expect(source.start).toHaveBeenCalledOnce();
  expect(source.connect).toHaveBeenCalledWith(analyser);
  player.interrupt();
  expect(source.stop).toHaveBeenCalledOnce();
  expect(source.disconnect).toHaveBeenCalledOnce();
  expect(level).toHaveBeenLastCalledWith(0);
  expect(decode).toHaveBeenCalledOnce();
  player.dispose();
  expect(cancelFrame).toHaveBeenCalledWith(17);
  expect(analyser.disconnect).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
});

it("does not start interrupted decoding and can speak a new chunk afterwards", async () => {
  const { player, source, chunk } = setup();
  player.enqueue(chunk);
  player.interrupt();
  await Promise.resolve();
  expect(source.start).not.toHaveBeenCalled();
  player.enqueue(chunk);
  await Promise.resolve();
  expect(source.start).toHaveBeenCalledOnce();
  player.dispose();
});
