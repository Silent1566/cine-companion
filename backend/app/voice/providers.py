import base64, json
import httpx
import edge_tts
from app.voice.base import TTSProvider, STTProvider
class EdgeTTSProvider:
 def __init__(self, communicator_factory=None): self.factory=communicator_factory or edge_tts.Communicate
 async def synthesize(self,text,voice):
  c=self.factory(text,voice); chunks=[]
  async for x in c.stream():
   if x.get("type")=="audio": chunks.append(x["data"])
  return b"".join(chunks),"mp3"
class OpenAIAudioProvider:
 def __init__(self,base_url,api_key="",tts_model="tts-1",stt_model="whisper-1",response_format="mp3",http_client=None):
  self.base_url=base_url.rstrip("/"); self.key=api_key; self.tts_model=tts_model; self.stt_model=stt_model; self.fmt=response_format; self.client=http_client; self.owned=http_client is None
 def _client(self): return self.client or httpx.AsyncClient()
 async def synthesize(self,text,voice):
  c=self._client(); r=await c.post(self.base_url+"/audio/speech",headers={"Authorization":"Bearer "+self.key} if self.key else {},json={"model":self.tts_model,"input":text,"voice":voice,"response_format":self.fmt})
  r.raise_for_status()
  if self.owned: await c.aclose()
  return r.content,self.fmt
 async def transcribe(self,audio_bytes,filename="audio.webm",content_type="audio/webm"):
  c=self._client(); r=await c.post(self.base_url+"/audio/transcriptions",headers={"Authorization":"Bearer "+self.key} if self.key else {},data={"model":self.stt_model},files={"file":(filename,audio_bytes,content_type)})
  r.raise_for_status()
  if self.owned: await c.aclose()
  return r.json()["text"]
class CustomHttpTTSProvider:
 def __init__(self,base_url,api_key="",provider="custom_http",options=None,http_client=None):
  self.url=base_url; self.key=api_key; self.options=options or {}; self.client=http_client; self.owned=http_client is None
 async def synthesize(self,text,voice):
  c=self.client or httpx.AsyncClient()
  r=await c.post(self.url,headers={"Authorization":"Bearer "+self.key} if self.key else {},json={"text":text,"voice":voice,**self.options})
  r.raise_for_status()
  if "json" in r.headers.get("content-type",""):
   data=r.json(); raw=data.get("audio_base64") or data.get("audio"); return base64.b64decode(raw),data.get("format","mp3")
  if self.owned: await c.aclose()
  return r.content,r.headers.get("x-audio-format","mp3")
class VoiceService:
 def __init__(self,router,tts_override=None,stt_override=None): self.router=router; self.tts_override=tts_override; self.stt_override=stt_override
 def _provider(self,slot):
  try:return self.router.get_configured_slot(slot)
  except AttributeError:return None
 def _make(self,slot):
  c=self._provider(slot)
  if c is None:return EdgeTTSProvider() if slot=="tts" else None
  if c.provider in ("openai","openai_tts","openai_whisper"):return OpenAIAudioProvider(c.base_url,c.api_key,c.model or "tts-1",c.model or "whisper-1",http_client=None)
  return CustomHttpTTSProvider(c.base_url,c.api_key,c.provider,c.options)
 async def synthesize(self,text,voice="zh-CN-XiaoxiaoNeural"):
  p=self.tts_override or self._make("tts")
  if p is None: raise ValueError("TTS provider not configured")
  return await p.synthesize(text,voice)
 async def transcribe(self,audio_bytes,filename="audio.webm",content_type="audio/webm"):
  p=self.stt_override or self._make("stt")
  if p is None: raise ValueError("STT provider not configured")
  return await p.transcribe(audio_bytes,filename,content_type)
