"""Local catalog state, background installs, and explicit provider-slot bindings."""

from __future__ import annotations

import asyncio
import json
import shutil
import tarfile
import tempfile
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from app.db.database import Database
from app.diagnostics import DiagnosticLog
from app.llm.router import ModelRouter, SlotConfig, SlotNotConfigured

from . import hardware, trials
from .catalog import CATALOG_BY_ID, LOCAL_MODEL_CATALOG, LocalModelSpec
from .hardware import OLLAMA_BASE_URL, HardwareDetector

_LLM_SLOTS = ("chat", "memory", "vision")
_OLLAMA_HELP = (
    "无法连接 Ollama。请先安装并启动 Ollama（https://ollama.com/download），"
    "或在 Windows 终端运行 winget install Ollama.Ollama，然后重新检测。"
)
_MAX_VOICE_BYTES = 2 * 1024**3
_PHASES = {"queued": "排队中", "downloading": "正在下载", "extracting": "正在解压",
           "ready": "安装完成", "failed": "安装失败"}
_INSTALL_ERRORS = {"RuntimeError", "ValueError", "OSError", "PermissionError", "ReadError",
                   "ConnectError", "ConnectTimeout", "ReadTimeout", "HTTPStatusError", "CancelledError"}


def _spec(model_id: str) -> LocalModelSpec:
    if model_id not in CATALOG_BY_ID:
        raise ValueError("未知的本地模型。")
    return CATALOG_BY_ID[model_id]


def _extract(archive: Path, destination: Path, archive_root: str) -> int:
    """Copy only plain files into a fresh staging tree, never apply archive metadata."""
    size = 0
    with tarfile.open(archive, "r|bz2") as tar:
        for index, member in enumerate(tar):
            path = PurePosixPath(member.name)
            if (path.is_absolute() or ".." in path.parts or "\\" in member.name or ":" in member.name
                    or any(p.endswith((".", " ")) for p in path.parts)
                    or not (member.isdir() or member.isfile())):
                raise ValueError("模型压缩包包含不安全的路径或链接。")
            if path.parts and path.parts[0] == archive_root:
                path = path.relative_to(archive_root)
            target = destination / path
            size += member.size
            if index >= 50000 or member.size < 0 or size > _MAX_VOICE_BYTES:
                raise ValueError("模型压缩包超出安全大小限制。")
            if member.isdir():
                target.mkdir(exist_ok=True, parents=True)
                continue
            target.parent.mkdir(exist_ok=True, parents=True)
            with tar.extractfile(member) as source, target.open("xb") as out:
                shutil.copyfileobj(source, out)
    if not size:
        raise ValueError("模型压缩包为空。")
    return size


class LocalModelManager:
    def __init__(self, db: Database, router: ModelRouter, data_dir: Path,
                 http_client: httpx.AsyncClient | None = None, detector: HardwareDetector | None = None):
        self.db = db
        self.router = router
        self.root = Path(data_dir).resolve() / "local-models"
        self.http_client = http_client
        self.detector = detector or HardwareDetector(http_client)
        self._hardware: dict | None = None
        self._probe_lock = asyncio.Lock()
        # Only the latest job for each catalog entry is retained.
        self._jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._deleting: set[str] = set()
        self._routing_lock = asyncio.Lock()
        self._trials: dict[str, trials.Trial] = {}
        self._rollback: dict[str, trials.Rollback] = {}
        self._last_trial: dict | None = None
        self.event_log = DiagnosticLog()

    async def aclose(self) -> None:
        tasks = list(self._tasks.items())
        for model_id, task in tasks:
            # A worker thread extracting files must finish before staging cleanup.
            if self._jobs[model_id]["status"] != "extracting":
                task.cancel()
        await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)

    async def _profile(self, refresh: bool = False) -> dict:
        async with self._probe_lock:
            if refresh or self._hardware is None:
                self._hardware = await self.detector.detect()
                runtime = "offline" if self._hardware["ollama_installed"] else "not_detected"
                self.event_log.record("ollama.detect", "online" if self._hardware["ollama_running"] else runtime)
            return self._hardware

    def _records(self) -> dict[str, dict]:
        with closing(self.db.connect()) as conn:
            rows = conn.execute("SELECT * FROM local_model_installs")
            return {row["model_id"]: dict(row) for row in rows}

    def _routing(self) -> tuple[dict, dict[str, list[str]]]:
        active = {spec.id: [] for spec in LOCAL_MODEL_CATALOG}
        routes = {"chat_model": "", "chat_provider": "", "memory_model": "",
                  "tts_provider": "edge_tts", "stt_provider": ""}
        for slot in (*_LLM_SLOTS, "tts", "stt"):
            try:
                cfg = self.router.get_slot(slot)
            except SlotNotConfigured:
                continue
            if slot in ("chat", "memory"):
                routes[f"{slot}_model"] = cfg.model
            if slot in ("chat", "tts", "stt"):
                routes[f"{slot}_provider"] = cfg.provider
            if cfg.slot != slot:  # inherited chat is not an explicit slot assignment
                continue
            for spec in LOCAL_MODEL_CATALOG:
                if ((cfg.provider == "ollama" and cfg.model == spec.model_tag)
                        or (cfg.provider == "local_sherpa" and cfg.model == spec.id)):
                    active[spec.id].append(slot)
        return routes, active

    async def get_status(self, refresh: bool = False) -> dict:
        hardware = await self._profile(refresh)
        records, (routes, active) = await asyncio.gather(
            asyncio.to_thread(self._records), asyncio.to_thread(self._routing),
        )
        models = []
        for spec in LOCAL_MODEL_CATALOG:
            record = records.get(spec.id, {})
            job = self._jobs.get(spec.id, {})
            path = record.get("local_path", "")
            installed = record.get("status") == "installed"
            if spec.kind == "llm":
                recommended = spec.id == hardware["recommended_llm_id"]
                if hardware["ollama_running"]:
                    installed = spec.model_tag in hardware["ollama_models"]
            else:
                recommended = spec.recommended_default
                installed = installed and bool(path) and Path(path).is_dir()
            error = job.get("error", record.get("error", ""))
            status = "installed" if installed else "not_installed"
            if job.get("status") in {"queued", "downloading", "extracting"}:
                status = "downloading"
            elif error:
                status = "error"
            models.append({
                **spec.to_dict(), "recommended_for_device": recommended, "installed": installed,
                "status": status, "active_slots": active[spec.id], "local_path": path, "error": error,
            })
        return {"hardware": hardware, "models": models, "active_routing": routes,
                "jobs": [job.copy() for job in reversed(self._jobs.values())],
                "rollback": self._rollback_ids()}

    def _record(self, spec: LocalModelSpec, path: str, size: int) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute(
                """INSERT INTO local_model_installs(model_id, kind, engine, status, local_path, size_bytes)
                   VALUES (?, ?, ?, 'installed', ?, ?)
                   ON CONFLICT(model_id) DO UPDATE SET status = 'installed', local_path = excluded.local_path,
                       size_bytes = excluded.size_bytes, error = '', updated_at = CURRENT_TIMESTAMP""",
                (spec.id, spec.kind, spec.engine, path, size),
            )

    def get_job(self, job_id: str) -> dict | None:
        return next((j.copy() for j in self._jobs.values() if j["job_id"] == job_id), None)

    async def diagnostics(self) -> dict:
        """Build a shareable report from an explicit, non-sensitive allowlist."""
        status = await self.get_status()
        hardware = status["hardware"]
        return {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "hardware": {
                key: hardware[key]
                for key in (
                    "cpu", "ram_gb", "gpu_name", "vram_gb",
                    "recommended_llm_id", "ollama_installed", "ollama_running",
                    "lmstudio_running", "sherpa_onnx_available",
                )
            },
            "models": [
                {
                    "id": model["id"], "kind": model["kind"],
                    "status": model["status"], "installed": model["installed"],
                    "active_slots": model["active_slots"],
                }
                for model in status["models"]
            ],
            "jobs": [
                {
                    "model_id": job["model_id"], "kind": job["kind"],
                    "status": job["status"], "progress": job["progress"],
                    "phase": _PHASES.get(job["status"], "未知状态"),
                    "error_type": (job["error_type"] if job.get("error_type") in _INSTALL_ERRORS else "Other")
                    if job["status"] == "failed" else "",
                }
                for job in status["jobs"]
            ],
            "last_trial": self._last_trial,
            "recent_events": self.event_log.snapshot(),
            "privacy": "仅含硬件和运行状态，不含聊天正文、画面、字幕、密钥、服务地址、原始错误或本机路径。",
        }

    async def start_install(self, model_id: str) -> dict:
        spec = _spec(model_id)
        self._check_available(spec)
        if model_id in self._deleting:
            raise ValueError("正在删除该模型。")
        if model_id in self._tasks:
            return self._jobs[model_id].copy()
        job = {"job_id": uuid4().hex, "model_id": model_id, "kind": spec.kind, "status": "queued",
               "progress": 0, "message": "等待下载", "error": ""}
        self._jobs.pop(model_id, None)
        self._jobs[model_id] = job
        self._tasks[model_id] = asyncio.create_task(self._install(spec, job))
        return job.copy()

    def _http(self, spec: LocalModelSpec):
        if self.http_client is not None:
            return nullcontext(self.http_client)
        return httpx.AsyncClient(trust_env=spec.engine != "ollama", timeout=httpx.Timeout(120, connect=5))

    async def _install(self, spec: LocalModelSpec, job: dict) -> None:
        started = monotonic()
        self.event_log.record("model.install", "downloading", kind=spec.kind)
        job.update(status="downloading", message="正在下载")
        try:
            async with self._http(spec) as client:
                if spec.engine == "ollama":
                    await self._pull(client, spec, job)
                else:
                    await self._download_voice(client, spec, job)
            job.update(status="ready", progress=100, message="安装完成")
        except asyncio.CancelledError:
            job.update(status="failed", message="安装取消", error="安装已取消。", error_type="CancelledError")
            raise
        except Exception as exc:
            job.update(status="failed", message="安装失败", error=str(exc) or type(exc).__name__,
                       error_type=type(exc).__name__)
        finally:
            outcome = "cancelled" if job.get("error_type") == "CancelledError" else job["status"]
            self.event_log.record("model.install", outcome, int((monotonic() - started) * 1000), kind=spec.kind)
            self._tasks.pop(spec.id, None)

    async def _pull(self, client: httpx.AsyncClient, spec: LocalModelSpec, job: dict) -> None:
        profile = await self._profile()
        if not profile["ollama_running"]:
            raise RuntimeError(_OLLAMA_HELP)
        base = profile["ollama_base_url"].rstrip("/")
        payload = {"name": spec.model_tag, "stream": True}
        total = 0
        try:
            async with client.stream("POST", f"{base}/api/pull", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    event = json.loads(line)
                    if event.get("error"):
                        raise RuntimeError(event["error"])
                    if event.get("status") == "success":
                        break
                    job["message"] = event.get("status") or "正在下载"
                    if event.get("total") and "completed" in event:
                        total = max(total, event["total"])
                        percent = 100 * event["completed"] // event["total"]
                        job["progress"] = max(job["progress"], min(99, percent))
                else:
                    raise RuntimeError("Ollama 下载中断，请重试。")
        except httpx.RequestError as exc:
            raise RuntimeError(_OLLAMA_HELP) from exc
        self._record(spec, "", total)
        tags = self._hardware["ollama_models"]
        if spec.model_tag not in tags:
            tags.append(spec.model_tag)

    def _voice_path(self, spec: LocalModelSpec, stored: str | None = None) -> Path:
        target = self.root / spec.id
        if (target.resolve() != target or self.root.resolve() != self.root
                or (stored is not None and Path(stored) != target)):
            raise ValueError("拒绝访问不安全的模型目录。")
        return target

    async def _download_voice(self, client: httpx.AsyncClient, spec: LocalModelSpec, job: dict) -> None:
        target = self._voice_path(spec)
        self.root.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            archive, staged = Path(temp) / "download.tar.bz2", Path(temp) / "model"
            async with client.stream("GET", spec.download_url, follow_redirects=True) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", 0))
                with archive.open("wb") as out:
                    async for chunk in response.aiter_bytes(256 * 1024):
                        out.write(chunk)
                        if out.tell() > _MAX_VOICE_BYTES:
                            raise ValueError("下载文件超过安全大小限制。")
                        if total:
                            job["progress"] = min(95, 95 * out.tell() // total)
            job.update(status="extracting", message="正在解压", progress=96)
            staged.mkdir()
            size = await asyncio.to_thread(_extract, archive, staged, spec.archive_root)
            # Keep the previous install usable until the entire archive has been verified.
            previous = Path(temp) / "previous"
            if target.exists():
                self._voice_path(spec).rename(previous)
            try:
                staged.rename(target)
                self._record(spec, str(target), size)
            except Exception:
                if not staged.exists():
                    target.rename(staged)
                if previous.exists():
                    previous.rename(target)
                raise

    async def activate(self, model_id: str, slots: list[str] | None = None, voice_id: str | None = None,
                       ollama_base_url: str | None = None) -> dict:
        spec = _spec(model_id)
        self._check_available(spec)
        if model_id in self._deleting:
            raise ValueError("正在删除该模型。")
        if spec.kind == "llm":
            slots = list(dict.fromkeys(slots or ["chat"]))
            if any(slot not in _LLM_SLOTS for slot in slots):
                raise ValueError("语言模型只能分配给 chat、memory 或 vision。")
            base = (ollama_base_url or (self._hardware or {}).get("ollama_base_url") or OLLAMA_BASE_URL)
            base = base.rstrip("/").removesuffix("/v1")
            url = urlsplit(base)
            if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.query or url.fragment:
                raise ValueError("Ollama 服务地址无效。")
            for slot in slots:
                self.router.upsert_slot(SlotConfig(
                    slot, "ollama", f"{base}/v1", spec.model_tag, api_key="", options={"local_model_id": spec.id},
                ))
                self._trials.pop(slot, None)
                self._rollback.pop(slot, None)
        else:
            slots = [spec.kind]
            record = self._records().get(spec.id)
            if not record or record["status"] != "installed":
                raise ValueError("请先安装离线语音模型。")
            path = self._voice_path(spec, record["local_path"])
            if not path.is_dir():
                raise ValueError("离线语音模型目录不存在，请重新安装。")
            options = {"model_dir": str(path), "model_tag": spec.model_tag}
            if spec.kind == "tts":
                options["voice_id"] = voice_id or spec.default_voice
            self.router.upsert_slot(SlotConfig(spec.kind, "local_sherpa", model=spec.id, options=options))
        return {"activated": True, "model_id": spec.id, "slots": slots}

    def _check_available(self, spec: LocalModelSpec) -> None:
        if spec.kind == "llm" and self._routing_lock.locked():
            raise ValueError("正在验证本地模型，请稍后再试。")

    def _trial_target(self, model_id: str, slot: str) -> tuple[LocalModelSpec, SlotConfig]:
        spec = _spec(model_id)
        if spec.kind != "llm" or slot not in ("chat", "memory"):
            raise ValueError("请选择对话或轻任务语言模型。")
        self._check_available(spec)
        if model_id in self._tasks or model_id in self._deleting:
            raise ValueError("模型正在安装或删除中。")
        return spec, SlotConfig(slot, "ollama", f"{hardware.OLLAMA_BASE_URL}/v1", spec.model_tag,
                                options={"local_model_id": spec.id})

    async def trial_model(self, model_id: str, slot: str) -> dict:
        spec, target = self._trial_target(model_id, slot)
        async with self._routing_lock:
            self._trials.pop(slot, None)  # Even a failed retry supersedes the previous result.
            previous = self.router.get_configured_slot(slot)
            if previous == target:
                raise ValueError("该槽位已在使用此模型。")
            started = monotonic()
            try:
                async with asyncio.timeout(trials.PROBE_SECONDS), self._http(spec) as client:
                    digest = await trials.probe(client, target)
            except trials.ProbeFailure as failure:
                reason = failure.args[0]
            except (TimeoutError, httpx.TimeoutException):
                reason = "timeout"
            except Exception:
                reason = "probe_failed"
            else:
                reason = "passed"
            duration = min(trials.PROBE_SECONDS * 1000, max(0, int((monotonic() - started) * 1000)))
            self._last_trial = {"ok": reason == "passed", "model_id": spec.id, "slot": slot,
                                "reason": reason, "duration_ms": duration}
            if reason != "passed":
                return self._last_trial.copy()
            ticket = trials.Trial(uuid4().hex, monotonic() + trials.TICKET_SECONDS, previous, target, digest)
            self._trials[slot] = ticket
            return {**self._last_trial, "trial_id": ticket.id}

    async def _local_digest(self, client: httpx.AsyncClient, previous: SlotConfig | None,
                            active: SlotConfig) -> str | None:
        # Never contact a previous cloud gateway or send its credentials.
        if previous is None or previous.provider != "ollama" or previous.base_url != active.base_url:
            return None
        if any(_spec(mid).model_tag == previous.model for mid in self._deleting | self._tasks.keys()):
            raise ValueError("上一模型正在安装或删除中。")
        return await trials.installed_digest(client, previous)

    async def confirm_trial(self, model_id: str, slot: str, trial_id: str) -> dict:
        spec, target = self._trial_target(model_id, slot)
        async with self._routing_lock:
            ticket = self._trials.get(slot)
            if not ticket or ticket.id != trial_id:
                raise ValueError("试跑结果无效，请重新试跑。")
            del self._trials[slot]
            if ticket.target != target or monotonic() >= ticket.expires:
                raise ValueError("试跑结果已失效，请重新试跑。")
            try:
                async with asyncio.timeout(3), self._http(spec) as client:
                    previous_digest = await self._local_digest(client, ticket.previous, target)
                    digest = await trials.installed_digest(client, target)
            except Exception:
                raise ValueError("无法验证本地运行时，请重新试跑。") from None
            # No await between the final persisted-slot check and the synchronous router write.
            if (digest != ticket.digest or monotonic() >= ticket.expires
                    or self.router.get_configured_slot(slot) != ticket.previous):
                raise ValueError("模型或当前配置已变化，请重新试跑。")
            self.router.upsert_slot(target)
            self._rollback[slot] = trials.Rollback(uuid4().hex, ticket.previous, target, previous_digest)
            return {"activated": True, "model_id": spec.id, "slots": [slot], "rollback_available": True}

    def _rollback_ids(self) -> dict[str, str]:
        for slot, undo in list(self._rollback.items()):
            if self.router.get_configured_slot(slot) != undo.active:
                del self._rollback[slot]
        return {slot: undo.id for slot, undo in self._rollback.items()}

    async def rollback_slot(self, slot: str, rollback_id: str) -> dict:
        if self._routing_lock.locked() or self._rollback_ids().get(slot) != rollback_id:
            raise ValueError("当前配置已变化或正在验证，未回退。")
        async with self._routing_lock:
            undo = self._rollback[slot]
            previous = undo.previous
            if previous is not None and undo.previous_digest is not None:
                spec = _spec(undo.active.options["local_model_id"])
                try:
                    async with asyncio.timeout(3), self._http(spec) as client:
                        digest = await self._local_digest(client, previous, undo.active)
                except Exception:
                    raise ValueError("无法验证上一模型，请检查安装状态。") from None
                if digest != undo.previous_digest:
                    raise ValueError("上一模型已变化，未回退。")
            if self.router.get_configured_slot(slot) != undo.active:
                raise ValueError("当前配置已变化，未回退。")
            if previous is None:
                self.router.delete_slot(slot)  # Restore inheritance, not the effective route.
            else:
                self.router.upsert_slot(previous)
            self._trials.pop(slot, None)
            del self._rollback[slot]
            return {"restored": True, "slot": slot}

    async def delete_model(self, model_id: str) -> dict:
        spec = _spec(model_id)
        self._check_available(spec)
        if model_id in self._tasks or model_id in self._deleting:
            raise ValueError("模型正在安装或删除中。")
        self._deleting.add(model_id)
        try:
            if spec.engine == "ollama":
                profile = await self._profile()
                base = profile["ollama_base_url"].rstrip("/")
                async with self._http(spec) as client:
                    try:
                        response = await client.request("DELETE", f"{base}/api/delete", json={"name": spec.model_tag})
                        response.raise_for_status()
                    except httpx.HTTPError as exc:
                        raise RuntimeError(_OLLAMA_HELP) from exc
                tags = self._hardware["ollama_models"]
                if spec.model_tag in tags:
                    tags.remove(spec.model_tag)
            else:
                record = self._records().get(model_id)
                if record and record["local_path"]:
                    path = self._voice_path(spec, record["local_path"])
                    if path.is_dir():
                        await asyncio.to_thread(shutil.rmtree, path)
            with closing(self.db.connect()) as conn, conn:
                conn.execute("DELETE FROM local_model_installs WHERE model_id = ?", (model_id,))
            # Release only bindings made by this hub, never a cloud or fallback slot.
            for slot in _LLM_SLOTS if spec.kind == "llm" else (spec.kind,):
                cfg = self.router.get_configured_slot(slot)
                if not cfg:
                    continue
                if spec.engine == "ollama":
                    owned = (cfg.provider == "ollama" and cfg.options.get("local_model_id") == model_id
                             and cfg.model == spec.model_tag and cfg.base_url == f"{base}/v1")
                else:
                    owned = (cfg.provider == "local_sherpa" and cfg.model == model_id
                             and cfg.options.get("model_dir") == str(self.root / spec.id))
                if owned:
                    self.router.delete_slot(slot)
            self._jobs.pop(model_id, None)
            return {"deleted": True, "model_id": model_id}
        finally:
            self._deleting.discard(model_id)
