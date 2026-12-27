"""Wire contract: viewer comments belong to a single state, never media metadata."""

import pytest
from pydantic import ValidationError

from app.watch.models import WatchStateUpdate


def test_viewer_window_is_opt_in_and_separate_from_media_ref():
    state = dict(watch_session_id="room", position_ms=23450)
    assert WatchStateUpdate(**state).matched_danmaku is None
    window = {"media_key": "webhtv:episode", "items": [{"at_ms": 23000, "text": "快看灯光"}]}
    update = WatchStateUpdate.model_validate({**state, "matched_danmaku": window}, strict=True)
    assert update.matched_danmaku.model_dump() == window
    assert update.media_ref is None
    for bad in (dict(window, items=[{"at_ms": -1, "text": "no"}]),
                dict(window, items=[{"at_ms": 50, "text": "no", "author": "someone"}]),
                dict(window, items=window["items"] * 31), dict(window, media_key="")):
        with pytest.raises(ValidationError):
            WatchStateUpdate.model_validate({**state, "matched_danmaku": bad}, strict=True)
