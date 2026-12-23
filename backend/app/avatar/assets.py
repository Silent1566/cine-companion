"""Persistent avatar asset storage with safe archive extraction."""

from __future__ import annotations

import io
import json
import shutil
import stat
import uuid
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath

from app.db.database import Database

_MAX_VRM_BYTES = 100 * 1024 * 1024
_MAX_ZIP_BYTES = 200 * 1024 * 1024
_MAX_ZIP_MEMBERS = 1000


def _is_unsafe_relpath(raw: str) -> bool:
    if not raw or "\0" in raw or raw.startswith(("/", "\\")):
        return True
    if len(raw) > 1 and raw[1] == ":":
        return True
    parts = PurePosixPath(raw.replace("\\", "/")).parts
    return ".." in parts


class AvatarAssetStore:
    def __init__(self, db: Database, assets_dir: Path) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir)
        self.assets_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _row(row: object) -> dict | None:
        if row is None:
            return None
        result = dict(row)
        result["expression_map"] = json.loads(result.pop("expression_map_json"))
        return result

    def list_assets(self) -> list[dict]:
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM avatar_assets ORDER BY is_builtin DESC, created_at ASC"
            ).fetchall()
        return [self._row(row) for row in rows if row is not None]

    def get_asset(self, asset_id: str) -> dict | None:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM avatar_assets WHERE id = ?", (asset_id,)).fetchone()
        return self._row(row)

    def update_asset(
        self,
        asset_id: str,
        name: str | None = None,
        expression_map: dict[str, str] | None = None,
    ) -> dict | None:
        fields: list[str] = []
        values: list[object] = []
        if name is not None:
            fields.append("name = ?")
            values.append(name)
        if expression_map is not None:
            fields.append("expression_map_json = ?")
            values.append(json.dumps(expression_map, ensure_ascii=False))
        if fields:
            values.append(asset_id)
            with closing(self.db.connect()) as conn, conn:
                conn.execute(f"UPDATE avatar_assets SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_asset(asset_id)

    def update_expression_map(self, asset_id: str, expression_map: dict[str, str]) -> dict | None:
        return self.update_asset(asset_id, expression_map=expression_map)

    def _insert(self, asset_id: str, name: str, fmt: str, entry: str) -> dict:
        with closing(self.db.connect()) as conn, conn:
            conn.execute(
                "INSERT INTO avatar_assets(id, name, format, entry_path) VALUES (?, ?, ?, ?)",
                (asset_id, name, fmt, entry),
            )
        result = self.get_asset(asset_id)
        if result is None:
            raise RuntimeError("Avatar asset insert failed")
        return result

    def import_vrm(self, name: str, data: bytes, filename: str = "model.vrm") -> dict:
        if not name.strip():
            raise ValueError("avatar name must not be empty")
        if not data or len(data) > _MAX_VRM_BYTES or not data.startswith(b"glTF"):
            raise ValueError("invalid VRM file")
        asset_id = str(uuid.uuid4())
        folder = self.assets_dir / asset_id
        try:
            folder.mkdir()
            (folder / "model.vrm").write_bytes(data)
            return self._insert(asset_id, name.strip(), "vrm", f"{asset_id}/model.vrm")
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def import_live2d_zip(self, name: str, data: bytes) -> dict:
        if not name.strip():
            raise ValueError("avatar name must not be empty")
        asset_id = str(uuid.uuid4())
        folder = self.assets_dir / asset_id
        try:
            try:
                archive_ctx = zipfile.ZipFile(io.BytesIO(data))
            except zipfile.BadZipFile as exc:
                raise ValueError("invalid zip archive") from exc
            with archive_ctx as archive:
                members = archive.infolist()
                if (
                    len(members) > _MAX_ZIP_MEMBERS
                    or sum(item.file_size for item in members) > _MAX_ZIP_BYTES
                ):
                    raise ValueError("zip limits exceeded")
                root = folder.resolve()
                validated: list[tuple[zipfile.ZipInfo, Path, str]] = []
                for item in members:
                    raw = item.filename
                    posix = raw.replace("\\", "/")
                    target = (root / posix).resolve()
                    if (
                        _is_unsafe_relpath(raw)
                        or stat.S_ISLNK(item.external_attr >> 16)
                        or not target.is_relative_to(root)
                    ):
                        raise ValueError(f"unsafe path: {raw}")
                    rel_posix = PurePosixPath(posix).as_posix()
                    validated.append((item, target, rel_posix))
                models = [rel for _, _, rel in validated if rel.lower().endswith(".model3.json")]
                if not models:
                    raise ValueError("missing .model3.json")
                folder.mkdir()
                total = 0
                for item, target, _ in validated:
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(item) as source, target.open("wb") as output:
                        while chunk := source.read(1024 * 1024):
                            total += len(chunk)
                            if total > _MAX_ZIP_BYTES:
                                raise ValueError("zip limits exceeded")
                            output.write(chunk)
            return self._insert(asset_id, name.strip(), "live2d", f"{asset_id}/{models[0]}")
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def resolve_asset_file(self, asset_id: str, relative_path: str) -> Path:
        if _is_unsafe_relpath(relative_path):
            raise ValueError("unsafe path")
        if self.get_asset(asset_id) is None:
            raise FileNotFoundError(asset_id)
        root = self.assets_dir.resolve()
        base = (root / asset_id).resolve()
        if not base.is_relative_to(root):
            raise ValueError("unsafe path")
        posix = relative_path.replace("\\", "/")
        current = base
        for part in PurePosixPath(posix).parts:
            if part in ("", "."):
                continue
            if part == "..":
                raise ValueError("unsafe path")
            current = current / part
            if current.is_symlink():
                raise ValueError("unsafe path")
        resolved = current.resolve()
        if not resolved.is_relative_to(base) or not resolved.is_file():
            raise FileNotFoundError(relative_path)
        return resolved

    def delete_asset(self, asset_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            row = conn.execute("SELECT is_builtin FROM avatar_assets WHERE id = ?", (asset_id,)).fetchone()
            if row is None:
                return False
            if row[0]:
                raise ValueError("cannot delete builtin asset")
            conn.execute(
                "UPDATE personas SET avatar_asset_id = 'builtin-default-3d' WHERE avatar_asset_id = ?",
                (asset_id,),
            )
            conn.execute("DELETE FROM avatar_assets WHERE id = ?", (asset_id,))
        shutil.rmtree(self.assets_dir / asset_id, ignore_errors=True)
        return True
