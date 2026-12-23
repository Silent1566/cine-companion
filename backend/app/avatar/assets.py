import json,sqlite3,uuid,zipfile,stat,shutil
from pathlib import Path
class AvatarAssetStore:
 def __init__(self,db,assets_dir): self.db=db; self.assets_dir=Path(assets_dir); self.assets_dir.mkdir(parents=True,exist_ok=True)
 def _row(self,row): 
  if row is None:return None
  d=dict(row); d["expression_map"]=json.loads(d.pop("expression_map_json")); return d
 def list_assets(self):
  with self.db.connect() as c:return [self._row(r) for r in c.execute("SELECT * FROM avatar_assets ORDER BY created_at")]
 def get_asset(self,asset_id):
  with self.db.connect() as c:return self._row(c.execute("SELECT * FROM avatar_assets WHERE id=?",(asset_id,)).fetchone())
 def update_expression_map(self,asset_id,expression_map):
  with self.db.connect() as c,c: c.execute("UPDATE avatar_assets SET expression_map_json=? WHERE id=?",(json.dumps(expression_map),asset_id))
  return self.get_asset(asset_id)
 def _create(self,name,fmt,path,folder):
  aid=str(uuid.uuid4())
  with self.db.connect() as c,c:c.execute("INSERT INTO avatar_assets(id,name,format,entry_path) VALUES(?,?,?,?)",(aid,name,fmt,path))
  return self.get_asset(aid)
 def import_vrm(self,name,data,filename="model.vrm"):
  if not data or len(data)>100*1024*1024 or not data.startswith(b"glTF"):raise ValueError("invalid VRM")
  aid=str(uuid.uuid4()); folder=self.assets_dir/aid; folder.mkdir()
  (folder/"model.vrm").write_bytes(data)
  with self.db.connect() as c,c:c.execute("INSERT INTO avatar_assets(id,name,format,entry_path) VALUES(?,?,?,?)",(aid,name,"vrm",(Path(aid)/"model.vrm").as_posix()))
  return self.get_asset(aid)
 def import_live2d_zip(self,name,data):
  import io
  try:z=zipfile.ZipFile(io.BytesIO(data))
  except Exception as e:raise ValueError("invalid zip") from e
  items=z.infolist()
  if len(items)>1000 or sum(i.file_size for i in items)>200*1024*1024:raise ValueError("zip limits exceeded")
  entries=[]
  for i in items:
   n=i.filename
   if "\0" in n or n.startswith(("/","\\")) or (len(n)>1 and n[1]==":") or ".." in Path(n.replace("\\","/")).parts or stat.S_ISLNK(i.external_attr>>16):raise ValueError(f"unsafe path: {n}")
   entries.append(i)
  models=[i.filename for i in entries if i.filename.lower().endswith(".model3.json")]
  if not models:raise ValueError("missing .model3.json")
  aid=str(uuid.uuid4()); folder=self.assets_dir/aid; folder.mkdir()
  for i in entries:
   target=(folder/i.filename.replace("\\","/")).resolve()
   if not target.is_relative_to(folder.resolve()):shutil.rmtree(folder,ignore_errors=True);raise ValueError(f"unsafe path: {i.filename}")
  z.extractall(folder)
  ep=(Path(aid)/models[0]).as_posix()
  with self.db.connect() as c,c:c.execute("INSERT INTO avatar_assets(id,name,format,entry_path) VALUES(?,?,?,?)",(aid,name,"live2d",ep))
  return self.get_asset(aid)
 def resolve_asset_file(self,asset_id,relative_path):
  a=self.get_asset(asset_id)
  if a is None:raise FileNotFoundError(asset_id)
  base=(self.assets_dir/asset_id).resolve(); p=(base/relative_path).resolve()
  if not p.is_relative_to(base) or any(x.is_symlink() for x in [p,*p.parents] if x!=base):raise ValueError("unsafe path")
  if not p.is_file():raise FileNotFoundError(relative_path)
  return p
 def delete_asset(self,asset_id):
  with self.db.connect() as c,c:
   r=c.execute("SELECT is_builtin FROM avatar_assets WHERE id=?",(asset_id,)).fetchone()
   if r is None:return False
   if r[0]:raise ValueError("cannot delete builtin asset")
   c.execute("UPDATE personas SET avatar_asset_id='builtin-default-3d' WHERE avatar_asset_id=?",(asset_id,))
   c.execute("DELETE FROM avatar_assets WHERE id=?",(asset_id,))
  shutil.rmtree(self.assets_dir/asset_id,ignore_errors=True); return True
