"""Offline Simplified Chinese subtitle OCR on the supplied WebHTV frame only."""

import asyncio
import base64
import io
import os
import re
import struct
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

from PIL import Image

_TIMEOUT = 4.0  # Leave time for cleanup inside read_frame's five-second budget.
_MAX_BASE64 = 8 * 1024 * 1024
_MAX_PIXELS = 4096 * 2160

# Static command. stdin: two little-endian int32 dimensions + Gray8 pixels.
# stdout: UTF-8 text. Never interpolate a frame or OCR text into PowerShell.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$ocr = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$lang = [Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new('zh-Hans-CN')
$engine = $ocr::TryCreateFromLanguage($lang)
if ($null -eq $engine) { exit 1 }

$reader = [IO.BinaryReader]::new([Console]::OpenStandardInput())
$width = $reader.ReadInt32()
$height = $reader.ReadInt32()
$pixels = $reader.ReadBytes($width * $height)
$buffer = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::AsBuffer($pixels)
$type = [Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$format = [Windows.Graphics.Imaging.BitmapPixelFormat,Windows.Graphics.Imaging,ContentType=WindowsRuntime]::Gray8
$bitmap = $type::CreateCopyFromBuffer($buffer, $format, $width, $height)

# Windows PowerShell 5.1 needs the generic AsTask(IAsyncOperation<T>) overload.
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Length -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}
$resultType = [Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$task = $asTask.MakeGenericMethod($resultType).Invoke($null, @($engine.RecognizeAsync($bitmap)))
$text = $task.GetAwaiter().GetResult().Text
$bytes = [Text.Encoding]::UTF8.GetBytes($text)
[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)
"""


def _subtitle_pixels(image: str) -> bytes:
    payload = re.sub(r"^data:image/jpe?g;base64,", "", image, flags=re.IGNORECASE)
    data = base64.b64decode(payload, validate=True)
    if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
        return b""
    with Image.open(io.BytesIO(data), formats=("JPEG",)) as frame:
        w, h = frame.size
        if max(w, h) > 4096 or w * h > _MAX_PIXELS:
            return b""
        strip = frame.crop((0, h * 7 // 10, w, h)).convert("L")

    # Enlarge small captions and turn bright strokes into dark ink on white.
    if w < 1280:
        strip = strip.resize((w * 2, strip.height * 2), Image.Resampling.BICUBIC)
    strip = strip.point(lambda value: 0 if value >= 180 else 255)
    return struct.pack("<ii", *strip.size) + strip.tobytes()


async def _recognize(pixels: bytes) -> str:
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    process = await asyncio.create_subprocess_exec(
        str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        output, _ = await process.communicate(pixels)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode:
        return ""
    line = " ".join(output.decode("utf-8").split())
    # Windows OCR inserts word separators even between consecutive Han characters.
    return re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", line)


async def read_local_strip(width: int, height: int, gray: bytes) -> str:
    """Recognize a bounded, already cropped Gray8 caption strip on Windows only."""
    if (sys.platform != "win32" or not 320 <= width <= 1280 or not 24 <= height <= 288
            or len(gray) != width * height):
        return ""
    try:
        pixels = struct.pack("<ii", width, height) + gray.translate(bytes([255] * 180 + [0] * 76))
        return (await asyncio.wait_for(_recognize(pixels), _TIMEOUT)).strip()[:240]
    except Exception:
        return ""


async def read_local_subtitle(image: str) -> str:
    """Read the bottom of a JPEG (base64 or data URI), or return empty if unavailable."""
    if sys.platform != "win32" or not isinstance(image, str) or not 0 < len(image) <= _MAX_BASE64:
        return ""
    try:
        pixels = await asyncio.to_thread(_subtitle_pixels, image)
        return await asyncio.wait_for(_recognize(pixels), _TIMEOUT) if pixels else ""
    except Exception:
        # Invalid frame, missing Windows support or timeout. Cancellation propagates.
        return ""
