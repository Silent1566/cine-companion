"""Synthetic frames only. The Windows integration test needs built-in zh-Hans OCR."""

import asyncio
import base64
import io
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.watch import local_ocr

pytestmark = pytest.mark.asyncio
_LINE = "河边柳树绿油油"


def _jpeg(frame: Image.Image) -> str:
    data = io.BytesIO()
    frame.save(data, "JPEG", quality=90)
    return base64.b64encode(data.getvalue()).decode("ascii")


def _frame(*, top: bool = False, bottom: bool = False) -> str:
    frame = Image.new("RGB", (960, 540), "#303030")
    if top or bottom:
        font = ImageFont.truetype(str(Path(os.environ["SystemRoot"]) / "Fonts/msyh.ttc"), 38)
        draw = ImageDraw.Draw(frame)
        for y, text in [(64, "天上白云飘悠悠" if top else ""), (475, _LINE if bottom else "")]:
            draw.text((480, y), text, font=font, anchor="mm", fill="white",
                      stroke_width=2, stroke_fill="black")
    return _jpeg(frame)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows OCR only")
async def test_native_chinese_ocr_reads_bottom_but_not_title_or_blank():
    windows = Path(os.environ["SystemRoot"])
    shell = windows / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not shell.is_file() or not (windows / "Fonts/msyh.ttc").is_file():
        pytest.skip("Windows PowerShell or Chinese font unavailable")
    probe = "[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]"
    languages = await asyncio.to_thread(
        subprocess.run, [shell, "-NoProfile", "-NonInteractive", "-Command",
                         probe + "::AvailableRecognizerLanguages.LanguageTag"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if b"zh-Hans-CN" not in languages.stdout:
        pytest.skip("Simplified Chinese OCR unavailable")

    uri = "data:image/jpeg;base64," + _frame(top=True, bottom=True)
    assert await local_ocr.read_local_subtitle(uri) == _LINE
    assert await local_ocr.read_local_subtitle(_frame(top=True)) == ""
    assert await local_ocr.read_local_subtitle(_frame()) == ""


@pytest.fixture
def spawn(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", os.getenv("SystemRoot", r"C:\Windows"))
    launch = AsyncMock()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
    return launch


async def test_rejects_bad_input_before_launching_ocr(spawn):
    jpeg = _frame()
    for image in (None, "", "%%%", jpeg[:20], jpeg + "!", "data:image/png;base64," + jpeg,
                  base64.b64encode(b"not a jpeg").decode(), "A" * 12_000_000,
                  _jpeg(Image.new("L", (4096, 3072)))):
        assert await local_ocr.read_local_subtitle(image) == ""
    spawn.assert_not_called()


async def test_pipes_only_a_cropped_frame_and_joins_chinese_characters(spawn):
    child = spawn.return_value
    child.returncode = 0
    child.communicate.return_value = (" 河 边 柳 树 绿 油 油\r\n".encode(), None)
    for image in (_frame(), "data:image/jpeg;base64," + _jpeg(Image.new("L", (1280, 720)))):
        assert await local_ocr.read_local_subtitle(image) == _LINE
    first, second = spawn.await_args_list
    assert first.args == second.args  # no input-dependent command line
    assert first.kwargs["stdin"] == first.kwargs["stdout"] == asyncio.subprocess.PIPE
    assert first.kwargs["stderr"] == asyncio.subprocess.DEVNULL
    assert child.communicate.await_args_list[0] != child.communicate.await_args_list[1]


async def test_missing_or_failed_ocr_is_not_a_subtitle(spawn):
    image = _frame()
    spawn.side_effect = FileNotFoundError()
    assert await local_ocr.read_local_subtitle(image) == ""
    spawn.side_effect = None
    spawn.return_value.returncode = 1
    spawn.return_value.communicate.return_value = (_LINE.encode(), None)
    assert await local_ocr.read_local_subtitle(image) == ""


@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_and_cancellation_both_reap_the_process(spawn, cancel, monkeypatch):
    started = asyncio.Event()

    async def hang(data):
        started.set()
        await asyncio.Future()

    child = spawn.return_value
    child.returncode = None
    child.kill = Mock()
    child.communicate.side_effect = hang
    if not cancel:
        monkeypatch.setattr(local_ocr, "_TIMEOUT", 0.2)
    task = asyncio.create_task(local_ocr.read_local_subtitle(_frame()))
    await asyncio.wait_for(started.wait(), 1)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert await asyncio.wait_for(task, 1) == ""
    child.kill.assert_called_once()
    child.wait.assert_awaited_once()
