"""Local AI Hub API."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.local_ai.manager import LocalModelManager

router = APIRouter(prefix="/api/v1/local-ai", tags=["local-ai"])


class InstallRequest(BaseModel):
    model_id: str


class ActivateRequest(InstallRequest):
    slots: list[str] | None = None
    voice_id: str | None = None
    ollama_base_url: str | None = None


def _manager(request: Request) -> LocalModelManager:
    return request.app.state.local_ai_manager


@router.get("/status")
async def status(request: Request, refresh: bool = False) -> dict:
    return await _manager(request).get_status(refresh=refresh)


@router.post("/detect")
async def detect(request: Request) -> dict:
    return await _manager(request).get_status(refresh=True)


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
