"""Optional CPU-only sherpa-onnx providers. Native models load off the event loop."""

from __future__ import annotations

import asyncio
import io
import struct
import sys
import wave
from array import array
from functools import cached_property
from pathlib import Path


def _sherpa():
    try:
        import sherpa_onnx
    except (ImportError, OSError) as exc:
        raise RuntimeError("无法加载 sherpa_onnx，请先安装离线语音运行库 sherpa-onnx。") from exc
    return sherpa_onnx


def _model_files(root: Path, quantized: bool = False) -> tuple[str, str]:
    model = root / ("model.int8.onnx" if quantized else "model.onnx")
    if not model.is_file():
        model = next(iter(sorted(root.glob("*.onnx"))), model)
    tokens = root / "tokens.txt"
    if not model.is_file() or not tokens.is_file():
        raise RuntimeError(f"模型目录 {root} 缺少 .onnx 或 tokens.txt，请重新安装模型。")
    return str(model), str(tokens)


def _pcm_wav(audio) -> bytes:
    pcm = array("h", (max(-32768, min(32767, round(float(x) * 32768))) for x in audio.samples))
    if not pcm:
        raise RuntimeError("离线语音合成未返回音频。")
    if sys.byteorder != "little":
        pcm.byteswap()
    result = io.BytesIO()
    with wave.open(result, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(audio.sample_rate)
        wav.writeframes(pcm.tobytes())
    return result.getvalue()


class LocalSherpaTTSProvider:
    def __init__(self, model_dir: str | Path, model_tag: str, default_voice: str = "0") -> None:
        self.model_dir = Path(model_dir)
        self.model_tag = model_tag
        self.default_voice = default_voice

    @cached_property
    def _engine(self):
        sherpa = _sherpa()
        root = self.model_dir
        model, tokens = _model_files(root)
        voices = root / "voices.bin"
        data = root / "espeak-ng-data"
        config = {
            "model": model, "tokens": tokens,
            "lexicon": ",".join(str(p) for p in sorted(root.glob("lexicon*.txt"))),
            "data_dir": str(data) if data.is_dir() else "",
        }
        if voices.is_file() or "kokoro" in self.model_tag.lower():
            if not voices.is_file():
                raise RuntimeError("Kokoro 模型目录缺少 voices.bin，请重新安装模型。")
            options = {"kokoro": sherpa.OfflineTtsKokoroModelConfig(**config, voices=str(voices))}
        else:
            options = {"vits": sherpa.OfflineTtsVitsModelConfig(**config)}
        rules = (root / name for name in ("phone.fst", "date.fst", "number.fst"))
        tts_config = sherpa.OfflineTtsConfig(
            model=sherpa.OfflineTtsModelConfig(**options, num_threads=2, provider="cpu"),
            rule_fsts=",".join(str(p) for p in rules if p.is_file()),
        )
        return sherpa.OfflineTts(tts_config)

    def _generate(self, text: str, voice: str) -> bytes:
        # Persona voices may contain an Edge name; only numeric IDs override the local speaker.
        selected = voice if voice and voice.isdecimal() else self.default_voice
        sid = int(selected or "0")
        return _pcm_wav(self._engine.generate(text, sid=sid, speed=1.0))

    async def synthesize(self, text: str, voice: str = "") -> tuple[bytes, str]:
        return await asyncio.to_thread(self._generate, text, voice), "wav"


def _read_wav(data: bytes) -> tuple[int, array]:
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            rate, width, channels = wav.getframerate(), wav.getsampwidth(), wav.getnchannels()
            raw = wav.readframes(wav.getnframes())
    except (EOFError, wave.Error, struct.error) as exc:
        raise RuntimeError("离线识别需要 PCM WAV 音频，请先将输入转换为 WAV。") from exc
    step = width * channels
    if not raw or len(raw) % step or width not in (1, 2, 3, 4):
        raise RuntimeError("无效的 PCM WAV 音频。")
    scale = (1 << (8 * width - 1)) * channels
    samples = array("f")
    for start in range(0, len(raw), step):
        # Mix channels before normalizing signed PCM (8-bit WAV is unsigned).
        frame = sum(int.from_bytes(raw[i:i + width], "little", signed=width > 1)
                    for i in range(start, start + step, width))
        samples.append((frame - (128 * channels if width == 1 else 0)) / scale)
    return rate, samples


class LocalSherpaSTTProvider:
    def __init__(self, model_dir: str | Path, model_tag: str) -> None:
        self.model_dir = Path(model_dir)
        self.model_tag = model_tag

    @cached_property
    def _recognizer(self):
        sherpa = _sherpa()
        model, tokens = _model_files(self.model_dir, quantized=True)
        return sherpa.OfflineRecognizer.from_sense_voice(
            model=model, tokens=tokens, num_threads=2, use_itn=True, provider="cpu",
        )

    def _decode(self, audio_bytes: bytes) -> str:
        rate, samples = _read_wav(audio_bytes)
        stream = self._recognizer.create_stream()
        stream.accept_waveform(rate, samples)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm",
                         content_type: str = "audio/webm") -> str:
        return await asyncio.to_thread(self._decode, audio_bytes)
