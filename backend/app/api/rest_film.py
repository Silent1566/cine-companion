"""Authenticated management of local film evidence. No network access except local model discovery."""

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from app.cine.film_types import FilmEntry, FilmPack


class FilmRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                # FastAPI normally echoes the offending input, including imported data.
                raise HTTPException(422, "请检查资料格式、字段长度和作品进度") from None

        return handle


router = APIRouter(prefix="/api/v1/film", route_class=FilmRoute)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=320)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(max_length=96)


@router.get("/notes")
def notes(request: Request, q: str = Query("", max_length=120), offset: int = Query(0, ge=0, le=10**8)):
    items, total = request.app.state.film.store.page(q.strip(), offset)
    return {"items": items, "total": total}


@router.post("/import")
def ingest(request: Request, pack: FilmPack):
    return {"added": request.app.state.film.store.import_pack(pack)}


@router.patch("/notes/{note_id}")
def correct(note_id: str, request: Request, body: Correction):
    try:
        text = FilmEntry(topic="订正", text=body.text, source="用户").text
    except ValueError:
        raise HTTPException(422, "请填写单行纯文本") from None
    result = request.app.state.film.store.correct(note_id, text)
    if result is None:
        raise HTTPException(404, "未找到该条资料")
    return result


@router.delete("/notes/{note_id}")
def remove(note_id: str, request: Request):
    if not request.app.state.film.store.delete(note_id):
        raise HTTPException(404, "未找到该条资料")
    return {"deleted": True}


@router.get("/local")
async def local(request: Request):
    film = request.app.state.film
    return {"model": film.store.model(), "available": await film.local.available()}


@router.put("/local")
async def select(request: Request, body: Selection):
    film = request.app.state.film
    installed = await film.local.available()
    if body.model and body.model not in installed:
        raise HTTPException(400, "请选择本机已安装且受支持的模型")
    film.pause()
    film.store.set_model(body.model)
    return {"model": body.model, "available": installed}
