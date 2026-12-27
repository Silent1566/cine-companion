"""Local AI Hub API."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.local_ai.manager import LocalModelManager

router = APIRouter(prefix="/api/v1/local-ai", tags=["local-ai"])


class InstallRequest(BaseModel):
    model_id: str


class ActivateRequest(InstallRequest, extra="forbid"):
    slots: list[str] | None = None
    voice_id: str | None = None
    ollama_base_url: str | None = None


class TrialRequest(InstallRequest, extra="forbid"):
    slot: str


class ConfirmRequest(TrialRequest):
    trial_id: str


class RollbackRequest(BaseModel, extra="forbid"):
    slot: str
    rollback_id: str


def _manager(request: Request) -> LocalModelManager:
    return request.app.state.local_ai_manager


@router.get("/status")
async def status(request: Request, refresh: bool = False) -> JSONResponse:
    result = await _manager(request).get_status(refresh=refresh)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/detect")
async def detect(request: Request) -> JSONResponse:
    return await status(request, refresh=True)


@router.get("/diagnostics")
async def diagnostics(request: Request) -> JSONResponse:
    report = await _manager(request).diagnostics()
    report["version"] = request.app.version
    return JSONResponse(report, headers={"Cache-Control": "no-store"})


@router.post("/install")
async def install(request: Request, body: InstallRequest) -> dict:
    try:
        return await _manager(request).start_install(body.model_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/jobs/{job_id}")
async def get_job(request: Request, job_id: str) -> dict:
    job = _manager(request).get_job(job_id)
    if job is None:
        raise HTTPException(404, "未找到安装任务。")
    return job


@router.post("/trial")
async def trial(request: Request, body: TrialRequest) -> JSONResponse:
    try:
        result = await _manager(request).trial_model(**body.model_dump())
    except ValueError:
        raise HTTPException(422, "暂时无法试跑，请检查模型和槽位。") from None
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/confirm")
async def confirm(request: Request, body: ConfirmRequest) -> dict:
    try:
        return await _manager(request).confirm_trial(**body.model_dump())
    except ValueError:
        raise HTTPException(422, "无法确认该配置，请重新试跑。") from None


@router.post("/rollback")
async def rollback(request: Request, body: RollbackRequest) -> dict:
    try:
        return await _manager(request).rollback_slot(**body.model_dump())
    except ValueError:
        raise HTTPException(422, "无法回退，请重新检查当前配置。") from None


@router.post("/activate")
async def activate(request: Request, body: ActivateRequest) -> dict:
    try:
        return await _manager(request).activate(**body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.delete("/models/{model_id}")
async def delete_model(request: Request, model_id: str) -> dict:
    try:
        return await _manager(request).delete_model(model_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from None
