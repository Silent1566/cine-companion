import re
from app.schemas.common import AvatarCommand
_TAG=re.compile(r"^\s*\[([^\]]*)\]")
_ALLOWED={"neutral","happy","amused","surprised","thinking","touched","annoyed","sleepy"}
def _parse(body):
 d={}
 for item in re.split(r"[|,]",body):
  sep=":" if ":" in item else "=" if "=" in item else None
  if sep:
   k,v=item.split(sep,1); d[k.strip()]=v.strip()
 try: intensity=max(0,min(1,float(d.get("intensity",.5))))
 except ValueError: intensity=.5
 e=d.get("emotion","neutral")
 return AvatarCommand(emotion=e if e in _ALLOWED else "neutral",intensity=intensity,gesture=d.get("gesture","none"),look_at=d.get("look_at","user"),speaking=d.get("speaking","false").lower() in ("true","1","yes"))
def extract_leading_tag(buffer):
 s=buffer.lstrip()
 if not s.startswith("["): return False,None,buffer
 m=_TAG.match(buffer)
 if not m: return True,None,""
 return True,_parse(m.group(1)),buffer[m.end():].lstrip()
class AvatarDirector:
 @staticmethod
 def parse_reply(raw_text):
  yes,cmd,clean=extract_leading_tag(raw_text)
  if yes and cmd is not None:return clean,cmd
  if yes:return raw_text,AvatarCommand()
  e="surprised" if "?" in raw_text or "？" in raw_text else "amused" if "哈哈" in raw_text else "happy" if "!" in raw_text or "！" in raw_text else "neutral"
  return raw_text,AvatarCommand(emotion=e,intensity=.35 if e!="neutral" else .5)
