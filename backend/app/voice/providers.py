"""Offline friendly TTS and STT provider adapters."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import os
import sys
import tempfile
from contextlib import AbstractAsyncContextManager, nullcontext
from typing import Any

import edge_tts
import httpx

from app.llm.router import ModelRouter, SlotConfig, SlotNotConfigured
from app.plugins.manager import PluginManager
from collections.abc import AsyncIterator
from app.voice.base import STTProvider, TTSProvider, split_sentences

logger = logging.getLogger(__name__)

_MALE_VOICE_HINTS = ("yunxi", "yunjian", "yunyang", "yunxia", "yunjie", "male")
_FEMALE_EDGE_FALLBACKS = ("zh-CN-XiaoyiNeural", "zh-CN-XiaoxiaoNeural", "zh-CN-XiaohanNeural")
_MALE_EDGE_FALLBACKS = ("zh-CN-YunxiNeural", "zh-CN-YunjianNeural", "zh-CN-YunyangNeural")


def _edge_voice_candidates(voice: str) -> list[str]:
    primary = (voice or "zh-CN-XiaoyiNeural").strip() or "zh-CN-XiaoyiNeural"
    low = primary.lower()
    pool = _MALE_EDGE_FALLBACKS if any(h in low for h in _MALE_VOICE_HINTS) else _FEMALE_EDGE_FALLBACKS
    seen: list[str] = []
    for item in (primary, *pool):
        if item not in seen:
            seen.append(item)
    return seen


async def _synthesize_windows_sapi(text: str, voice: str) -> tuple[bytes, str]:
    """Offline Windows SAPI WAV fallback when Microsoft Edge TTS rejects/blocks the IP."""
    fd, wav_path = tempfile.mkstemp(prefix="cine_tts_", suffix=".wav")
    os.close(fd)
    prefer_male = any(h in (voice or "").lower() for h in _MALE_VOICE_HINTS)
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$vs = $s.GetInstalledVoices() | Where-Object { $_.Enabled }; "
        + ("$pick = $vs | Where-Object { $_.VoiceInfo.Name -match 'Kangkang' } | Select-Object -First 1; " if prefer_male else "$pick = $vs | Where-Object { $_.VoiceInfo.Name -match 'Yaoyao|Huihui' } | Select-Object -First 1; ")
        + "if (-not $pick) { $pick = $vs | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1 }; "
        "if ($pick) { $s.SelectVoice($pick.VoiceInfo.Name) }; "
        "$s.SetOutputToWaveFile($env:CINE_TTS_OUT); "
        "$s.Speak($env:CINE_TTS_TEXT); "
        "$s.Dispose()"
    )
    env = {**os.environ, "CINE_TTS_OUT": wav_path, "CINE_TTS_TEXT": text}
    try:
        proc = await asyncio.create_subprocess_exec(
            "powershell", "-NoProfile", "-NonInteractive", "-Command", script,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, env=env,
        )
        await asyncio.wait_for(proc.wait(), timeout=15.0)
        if proc.returncode != 0:
            raise RuntimeError("Local Windows SAPI synthesis failed")
        data = await asyncio.to_thread(lambda: open(wav_path, "rb").read())
        if not data:
            raise RuntimeError("Local Windows SAPI returned empty audio")
        return data, "wav"
    finally:
        try:
            os.unlink(wav_path)
        except OSError:
            pass


class EdgeTTSProvider:
    def __init__(
        self,
        communicator_factory: Any = None,
        *,
        attempt_timeout: float = 12.0,
        enable_local_fallback: bool | None = None,
    ) -> None:
        self.factory = communicator_factory or edge_tts.Communicate
        self.attempt_timeout = attempt_timeout
        self.enable_local_fallback = (
            (communicator_factory is None and sys.platform == "win32")
            if enable_local_fallback is None else enable_local_fallback
        )

    async def _synthesize_edge(self, text: str, voice: str) -> bytes:
        chunks: list[bytes] = []
        async with asyncio.timeout(self.attempt_timeout):
            async for item in self.factory(text, voice).stream():
                if item.get("type") == "audio":
                    chunks.append(item["data"])
        audio = b"".join(chunks)
        if not audio:
            raise RuntimeError(f"Edge TTS returned no audio for {voice}")
        return audio

    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        last_error: Exception | None = None
        for candidate in _edge_voice_candidates(voice):
            try:
                return await self._synthesize_edge(text, candidate), "mp3"
            except Exception as exc:
                last_error = exc
                logger.warning("Edge TTS failed for voice %s (%s); trying fallback", candidate, type(exc).__name__)
        if self.enable_local_fallback:
            try:
                return await _synthesize_windows_sapi(text, voice)
            except Exception as sapi_exc:
                logger.warning("Windows SAPI TTS fallback failed (%s)", type(sapi_exc).__name__)
        assert last_error is not None
        raise last_error


class _HttpProvider:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self.http_client = http_client

    def _http(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        if self.http_client is not None:
            return nullcontext(self.http_client)
        return httpx.AsyncClient(timeout=60.0)


class OpenAIAudioProvider(_HttpProvider):
    def __init__(self, base_url: str, api_key: str = "", tts_model: str = "tts-1",
                 stt_model: str = "whisper-1", response_format: str = "mp3",
                 http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(http_client)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.tts_model = tts_model
        self.stt_model = stt_model
        self.response_format = response_format

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        async with self._http() as client:
            response = await client.post(
                f"{self.base_url}/audio/speech", headers=self._headers(),
                json={"model": self.tts_model, "input": text, "voice": voice,
                      "response_format": self.response_format},
            )
            response.raise_for_status()
            return response.content, self.response_format

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm",
                         content_type: str = "audio/webm") -> str:
        async with self._http() as client:
            response = await client.post(
                f"{self.base_url}/audio/transcriptions", headers=self._headers(),
                data={"model": self.stt_model},
                files={"file": (filename, audio_bytes, content_type)},
            )
            response.raise_for_status()
            payload = response.json()
        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str):
            raise RuntimeError("Provider returned no transcription")
        return text


class CustomHttpTTSProvider(_HttpProvider):
    def __init__(self, base_url: str, api_key: str = "", provider: str = "custom_http",
                 options: dict[str, Any] | None = None,
                 http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(http_client)
        self.base_url = base_url
        self.api_key = api_key
        self.provider = provider
        self.options = options or {}

    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with self._http() as client:
            response = await client.post(self.base_url, headers=headers,
                                         json={"text": text, "voice": voice, **self.options})
            response.raise_for_status()
            if "json" in response.headers.get("content-type", "").lower():
                payload = response.json()
                encoded = payload.get("audio_base64") or payload.get("audio")
                if not isinstance(encoded, str):
                    raise RuntimeError("Provider JSON response contains no audio")
                try:
                    return base64.b64decode(encoded, validate=True), payload.get("format", "mp3")
                except (ValueError, binascii.Error) as exc:
                    raise RuntimeError("Provider returned invalid base64 audio") from exc
            return response.content, response.headers.get("x-audio-format", "mp3")


class VoiceService:
    def __init__(self, router: ModelRouter, tts_override: TTSProvider | None = None,
                 stt_override: STTProvider | None = None,
                 http_client: httpx.AsyncClient | None = None,
                 plugin_manager: PluginManager | None = None) -> None:
        self.plugin_manager = plugin_manager
        self.router = router
        self.tts_override = tts_override
        self.stt_override = stt_override
        self.http_client = http_client

    def _config(self, slot: str) -> SlotConfig | None:
        try:
            return self.router.get_slot(slot)
        except SlotNotConfigured:
            return None

    def _make_tts(self) -> TTSProvider:
        config = self._config("tts")
        if config is None or config.provider == "edge_tts":
            return EdgeTTSProvider()
        if config.provider == "local_sherpa":
            from app.local_ai.voice_runtime import LocalSherpaTTSProvider
            model_dir = str(config.options.get("model_dir", "")).strip()
            model_tag = str(config.options.get("model_tag", "")).strip()
            default_voice = str(config.options.get("voice_id", "0")).strip() or "0"
            return LocalSherpaTTSProvider(model_dir=model_dir, model_tag=model_tag, default_voice=default_voice)
        if config.provider in {"openai", "openai_tts", "openai_whisper"}:
            if not config.base_url:
                raise RuntimeError("TTS provider base_url is not configured")
            return OpenAIAudioProvider(config.base_url, config.api_key, config.model or "tts-1",
                                       config.model or "whisper-1",
                                       config.options.get("response_format", "mp3"), self.http_client)
        if config.provider in {"fish_audio", "gpt_sovits", "cosyvoice", "custom_http"}:
            if not config.base_url:
                raise RuntimeError("TTS provider base_url is not configured")
            return CustomHttpTTSProvider(config.base_url, config.api_key, config.provider,
                                         config.options, self.http_client)
        raise RuntimeError(f"Unsupported TTS provider: {config.provider}")

    def _make_stt(self) -> STTProvider:
        config = self._config("stt")
        if config is None:
            raise RuntimeError("STT provider not configured")
        if config.provider == "local_sherpa":
            from app.local_ai.voice_runtime import LocalSherpaSTTProvider
            model_dir = str(config.options.get("model_dir", "")).strip()
            model_tag = str(config.options.get("model_tag", "")).strip()
            return LocalSherpaSTTProvider(model_dir=model_dir, model_tag=model_tag)
        if config.provider in {"openai", "openai_tts", "openai_whisper"}:
            if not config.base_url:
                raise RuntimeError("STT provider base_url is not configured")
            return OpenAIAudioProvider(config.base_url, config.api_key,
                                       config.model or "tts-1", config.model or "whisper-1",
                                       http_client=self.http_client)
        raise RuntimeError("STT provider not configured")

    async def synthesize(self, text: str, voice: str = "zh-CN-XiaoxiaoNeural") -> tuple[bytes, str]:
        if not text.strip():
            raise ValueError("text must not be empty")
        if voice.startswith("plugin:"):
            if self.plugin_manager is not None:
                result = await self.plugin_manager.synthesize_voice(voice, text)
                if result is not None:
                    return result
            voice = "zh-CN-XiaoxiaoNeural"
        provider = self.tts_override or self._make_tts()
        return await provider.synthesize(text, voice)

    async def synthesize_sentences(
        self, text: str, voice: str = "zh-CN-XiaoxiaoNeural"
    ) -> AsyncIterator[tuple[int, str, bytes, str]]:
        """Split text into sentences and yield (seq, sentence, audio_bytes, fmt) sequentially."""
        if not text.strip():
            raise ValueError("text must not be empty")
        ready, tail = split_sentences(text)
        sentences = [*ready, *([tail.strip()] if tail.strip() else [])]
        for seq, sentence in enumerate(sentences):
            audio_bytes, fmt = await self.synthesize(sentence, voice)
            yield seq, sentence, audio_bytes, fmt

    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm",
                         content_type: str = "audio/webm") -> str:
        if not audio_bytes:
            raise ValueError("audio file must not be empty")
        provider = self.stt_override or self._make_stt()
        return await provider.transcribe(audio_bytes, filename, content_type)
