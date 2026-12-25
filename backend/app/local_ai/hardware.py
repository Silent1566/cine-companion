"""Bounded, best-effort hardware and loopback runtime discovery."""

from __future__ import annotations

import asyncio
import ctypes
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

import httpx

from .catalog import recommend_llm_tier

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
_TIMEOUT = 1.5


def _cpu_name() -> str:
    if sys.platform == "win32":
        import winreg

        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as cpu:
            return winreg.QueryValueEx(cpu, "ProcessorNameString")[0].strip()
    if sys.platform.startswith("linux"):
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as info:
            for line in info:
                if line.startswith("model name"):
                    return line.partition(":")[2].strip()
    return platform.processor() or platform.machine()


def _ram_gb() -> float:
    if sys.platform == "win32":
        kib = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kib)):
            return round(kib.value / 1024**2, 2)
        return 0.0
    return round(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 1024**3, 2)


def _output(*command: str) -> str:
    return subprocess.run(
        command, capture_output=True, check=True, timeout=1.2, text=True, errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout


def _windows_gpu() -> tuple[str, float]:
    import winreg

    # The QWORD avoids the 4 GiB limit of Win32_VideoController.AdapterRAM.
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    cards = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as display:
        for i in range(winreg.QueryInfoKey(display)[0]):
            try:
                with winreg.OpenKey(display, winreg.EnumKey(display, i)) as card:
                    name = winreg.QueryValueEx(card, "DriverDesc")[0]
                    try:
                        size = winreg.QueryValueEx(card, "HardwareInformation.qwMemorySize")[0]
                    except OSError:
                        size = 0
                    cards.append((name, size / 1024**3))
            except OSError:
                continue
    return max(cards, key=lambda card: card[1], default=("", 0.0))


def _gpu() -> tuple[str, float]:
    try:
        output = _output("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits")
        cards = []
        for line in output.splitlines():
            name, _, mib = line.rpartition(",")
            if mib.strip().isdigit():
                cards.append((name.strip(), int(mib) / 1024))
        if cards:
            return max(cards, key=lambda card: card[1])
    except (OSError, subprocess.SubprocessError):
        pass
    if sys.platform == "win32":
        return _windows_gpu()
    for size in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        product = size.with_name("product_name")
        name = product.read_text().strip() if product.exists() else size.parents[1].name
        return name, int(size.read_text()) / 1024**3
    for line in _output("lspci").splitlines():
        if any(label in line for label in ("VGA compatible", "3D controller", "Display controller")):
            return line.partition(": ")[2], 0.0
    return "", 0.0


async def _probe(function, fallback):
    try:
        return await asyncio.wait_for(asyncio.to_thread(function), _TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError, ImportError, AttributeError, TypeError):
        return fallback


async def _models(client: httpx.AsyncClient, url: str, key: str, field: str) -> tuple[bool, list[str]]:
    try:
        async with asyncio.timeout(_TIMEOUT):
            response = await client.get(url, timeout=_TIMEOUT)
            response.raise_for_status()
            entries = response.json().get(key)
            if isinstance(entries, list):
                return True, [m[field] for m in entries if isinstance(m, dict) and isinstance(m.get(field), str)]
    except (httpx.HTTPError, TimeoutError, ValueError, AttributeError):
        pass
    return False, []


class HardwareDetector:
    def __init__(self, http_client: httpx.AsyncClient | None = None) -> None:
        self.http_client = http_client

    async def detect(self) -> dict:
        client = nullcontext(self.http_client) if self.http_client else httpx.AsyncClient(trust_env=False)
        async with client as http:
            cpu, ram, (gpu, vram), cli, sherpa, ollama, studio = await asyncio.gather(
                _probe(_cpu_name, os.getenv("PROCESSOR_IDENTIFIER", "")),
                _probe(_ram_gb, 0.0),
                _probe(_gpu, ("", 0.0)),
                _probe(lambda: shutil.which("ollama") is not None, False),
                _probe(lambda: importlib.util.find_spec("sherpa_onnx") is not None, False),
                _models(http, f"{OLLAMA_BASE_URL}/api/tags", "models", "name"),
                _models(http, "http://127.0.0.1:1234/v1/models", "data", "id"),
            )
        return {
            "cpu": cpu, "ram_gb": ram, "gpu_name": gpu, "vram_gb": round(vram, 2),
            "recommended_llm_id": recommend_llm_tier(ram, vram),
            "ollama_installed": cli, "ollama_running": ollama[0],
            "ollama_base_url": OLLAMA_BASE_URL, "ollama_models": ollama[1],
            "lmstudio_running": studio[0], "lmstudio_models": studio[1],
            "sherpa_onnx_available": sherpa,
        }
