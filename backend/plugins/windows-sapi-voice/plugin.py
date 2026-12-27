"""SDK v1 voice provider using the existing local Windows speech adapter."""

from app.voice.providers import _synthesize_windows_sapi


async def synthesize_voice(arguments: dict, ctx: dict) -> tuple[bytes, str]:
    return await _synthesize_windows_sapi(arguments["text"], arguments["voice"])
