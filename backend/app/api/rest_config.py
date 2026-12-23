"""Authenticated provider configuration, voice and avatar endpoints."""
import base64
from typing import Literal
from dataclasses import replace
from fastapi import APIRouter,HTTPException,Request,UploadFile,File,Form
from fastapi.responses import FileResponse,Response
from pydantic import BaseModel,ConfigDict,Field,SecretStr,TypeAdapter
from starlette.concurrency import run_in_threadpool
from app.llm.router import ModelRouter,SlotConfig
from app.auth import verify_ws_token
router=APIRouter(prefix="/api/v1")
files_router=APIRouter()
Slot=Literal["chat","vision","memory","embedding","tts","stt","tmdb","douban"]
class SlotUpdate(BaseModel):
 model_config=ConfigDict(extra="forbid")
 slot:Slot; provider:str|None=None; base_url:str|None=None; model:str|None=None; api_key:SecretStr|None=None; options:dict|None=None
 def apply(self,current):
  if current is None:
   if not self.provider:raise HTTPException(422,"provider is required for a new slot")
   current=SlotConfig(self.slot,self.provider)
  v=self.model_dump(exclude_none=True,exclude={"slot","api_key"})
  if self.api_key is not None:v["api_key"]=self.api_key.get_secret_value()
  return replace(current,**v)
class SlotUpdates(BaseModel):
 model_config=ConfigDict(extra="forbid"); slots:list[SlotUpdate]=Field(min_length=1)
adapter=TypeAdapter(SlotUpdate|SlotUpdates)
@router.get("/config/providers")
def list_providers(request: Request):return {"slots":request.app.state.model_router.list_redacted()}
def _save_slots(m,updates):
 if len({x.slot for x in updates})!=len(updates):raise HTTPException(422,"Each provider slot may appear only once")
 configs=[u.apply(m.get_configured_slot(u.slot)) for u in updates]
 for config in configs:m.upsert_slot(config)
 return {"slots":m.list_redacted()}
@router.put("/config/providers")
async def put_providers(request: Request):
 try:x=adapter.validate_python(await request.json())
 except ValueError:raise HTTPException(422,"Invalid provider configuration") from None
 return await run_in_threadpool(_save_slots,request.app.state.model_router,x.slots if isinstance(x,SlotUpdates) else [x])
class TTSRequest(BaseModel):
 text:str; voice:str="zh-CN-XiaoxiaoNeural"
@router.post("/voice/tts")
async def tts(payload:TTSRequest,request:Request,raw:bool=False):
 data,fmt=await request.app.state.voice_service.synthesize(payload.text,payload.voice)
 if raw:return Response(data,media_type="audio/"+fmt)
 return {"format":fmt,"audio_base64":base64.b64encode(data).decode(),"voice":payload.voice}
@router.post("/voice/transcribe")
async def transcribe(request:Request,file:UploadFile=File(...)):
 return {"text":await request.app.state.voice_service.transcribe(await file.read(),file.filename or "audio.webm",file.content_type or "audio/webm")}
@router.get("/avatars")
def avatars(request: Request):return {"avatars":request.app.state.avatar_store.list_assets()}
@router.post("/avatars",status_code=201)
async def import_avatar(request:Request,file:UploadFile=File(...),name:str=Form(...),format:str|None=Form(None)):
 data=await file.read(); kind=(format or file.filename or "").lower()
 try:
  if kind=="vrm" or kind.endswith(".vrm"):return await run_in_threadpool(request.app.state.avatar_store.import_vrm,name,data,file.filename or "model.vrm")
  return await run_in_threadpool(request.app.state.avatar_store.import_live2d_zip,name,data)
 except ValueError as e:raise HTTPException(400,str(e)) from e
@router.patch("/avatars/{asset_id}")
def patch_avatar(asset_id: str, request: Request, payload: dict):
 result=None
 if "expression_map" in payload:result=request.app.state.avatar_store.update_expression_map(asset_id,payload["expression_map"])
 if result is None:raise HTTPException(404,"Avatar not found")
 return result
@router.delete("/avatars/{asset_id}")
def delete_avatar(asset_id: str, request: Request):
 try:ok=request.app.state.avatar_store.delete_asset(asset_id)
 except ValueError as e:raise HTTPException(400,str(e)) from e
 if not ok:raise HTTPException(404,"Avatar not found")
 return {"ok":True}
@files_router.get("/api/v1/avatars/{asset_id}/files/{file_path:path}")
def avatar_file(asset_id,file_path,request:Request,token:str|None=None):
 auth=request.headers.get("Authorization") or token
 if not verify_ws_token(auth,request.app.state.settings):raise HTTPException(401,"Missing or invalid bearer token")
 try:path=request.app.state.avatar_store.resolve_asset_file(asset_id,file_path)
 except (ValueError,FileNotFoundError):raise HTTPException(404,"Avatar file not found") from None
 return FileResponse(path)
