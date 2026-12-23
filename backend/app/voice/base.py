"""Voice provider interfaces and sentence splitting."""
import re
from typing import Protocol
_TERMINATOR = re.compile(r"[。！？!?…\.\n]+")
def split_sentences(buffer: str) -> tuple[list[str], str]:
    ready: list[str] = []
    start = 0
    for match in _TERMINATOR.finditer(buffer):
        sentence = buffer[start:match.end()].strip()
        if sentence: ready.append(sentence)
        start = match.end()
    return ready, buffer[start:]
class TTSProvider(Protocol):
    async def synthesize(self, text: str, voice: str) -> tuple[bytes, str]: ...
class STTProvider(Protocol):
    async def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm", content_type: str = "audio/webm") -> str: ...
