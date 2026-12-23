import io
import zipfile
from pathlib import Path

import pytest

from app.avatar.assets import AvatarAssetStore
from app.avatar.director import AvatarDirector
from app.db.database import Database
from app.voice.base import split_sentences


def test_sentence_splitter_and_avatar_director() -> None:
    ready, tail = split_sentences("这反转太绝了！你猜到凶手了吗？其实我")
    assert ready == ["这反转太绝了！", "你猜到凶手了吗？"]
    assert tail == "其实我"
    clean, cmd = AvatarDirector.parse_reply("[emotion:surprised|gesture:lean_in] 卧槽真是他！")
    assert clean == "卧槽真是他！"
    assert cmd.emotion == "surprised"
    assert cmd.gesture == "lean_in"


def test_avatar_zip_rejects_path_traversal(tmp_path: Path) -> None:
    db = Database(tmp_path / "cine.db")
    db.initialize()
    store = AvatarAssetStore(db, tmp_path / "avatars")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    with pytest.raises(ValueError, match="unsafe path"):
        store.import_live2d_zip("bad-pack", buf.getvalue())
