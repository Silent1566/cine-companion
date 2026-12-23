"""SQLite-backed four-layer memory storage and hybrid recall."""

from __future__ import annotations

import json
import math
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, timezone
from typing import Any, Literal

from app.db.database import Database

from .tokenizer import build_fts_match_query, build_search_tokens

MemoryKind = Literal["episodic", "preference", "disliked", "fact", "inside_joke", "prediction"]
TraitCategory = Literal[
    "genre_like", "genre_dislike", "creator_like", "trope_dislike", "pacing_pref", "mood_pref",
]


def _new_id() -> str:
    return str(uuid.uuid4())


def _json_value(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list, tuple, int, float, bool)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return default if default is not None else value


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    if "embedding_json" in result:
        result["embedding"] = _json_value(result.pop("embedding_json"), None)
    return result


def _diary_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    result["media_ref"] = _json_value(result.pop("media_ref_json"), {})
    result["highlights"] = _json_value(result.pop("highlights_json"), [])
    return result


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _recency(created_at: str | None) -> float:
    if not created_at:
        return 0.0
    try:
        parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds() / 86400.0)
        return math.exp(-age_days / 30.0)
    except ValueError:
        return 0.0


def _cosine(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    try:
        dot = sum(float(a) * float(b) for a, b in zip(left, right))
        left_norm = math.sqrt(sum(float(a) * float(a) for a in left))
        right_norm = math.sqrt(sum(float(b) * float(b) for b in right))
    except (TypeError, ValueError):
        return 0.0
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return max(0.0, min(1.0, (dot / (left_norm * right_norm) + 1.0) / 2.0))


class MemoryStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return _row_to_dict(row) if row is not None else None

    def add_memory(
        self, persona_id: str, kind: str, summary: str, detail: str = "",
        media_ref_key: str | None = None, importance: int = 3,
        embedding: list[float] | None = None, source_session_id: str | None = None,
    ) -> dict[str, Any]:
        with closing(self.db.connect()) as conn, conn:
            return self._insert_memory(
                conn, persona_id, kind, summary, detail, media_ref_key, importance,
                embedding, source_session_id,
            )

    @staticmethod
    def _insert_memory(
        conn: sqlite3.Connection, persona_id: str, kind: str, summary: str, detail: str,
        media_ref_key: str | None, importance: int, embedding: list[float] | None,
        source_session_id: str | None,
    ) -> dict[str, Any]:
        memory_id = _new_id()
        tokens = build_search_tokens(f"{summary} {detail}")
        vector = json.dumps(embedding, allow_nan=False) if embedding is not None else None
        row = conn.execute(
            """INSERT INTO memories(
                id, persona_id, kind, summary, detail, search_tokens, media_ref_key,
                importance, embedding_json, source_session_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
            (memory_id, persona_id, kind, summary, detail, tokens, media_ref_key,
             importance, vector, source_session_id),
        ).fetchone()
        MemoryStore._index_memory(conn, row)
        return _row_to_dict(row)

    @staticmethod
    def _index_memory(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
        conn.execute(
            """INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens)
            VALUES (:id, :persona_id, :summary, :detail, :search_tokens)""", dict(row),
        )

    def list_memories(
        self, persona_id: str, query: str | None = None, kind: str | None = None,
        include_superseded: bool = False, limit: int = 50,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        params: list[Any] = [persona_id]
        where = ["m.persona_id = ?"]
        if not include_superseded:
            where.append("m.superseded_by IS NULL")
        if kind:
            where.append("m.kind = ?")
            params.append(kind)
        order = "m.created_at DESC, m.rowid DESC"
        if query is not None and query.strip():
            match_query = build_fts_match_query(query)
            if not match_query:
                return []
            where.append(
                "m.id IN (SELECT memory_id FROM memories_fts WHERE memories_fts MATCH ? AND persona_id = ?)"
            )
            params.extend([match_query, persona_id])
        params.append(limit)
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                f"SELECT m.* FROM memories m WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?",
                params,
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def update_memory(self, memory_id: str, **changes: Any) -> dict[str, Any] | None:
        allowed = {
            "kind", "summary", "detail", "media_ref_key", "importance", "embedding", "source_session_id",
        }
        if unknown := changes.keys() - allowed:
            raise ValueError(f"Unknown memory fields: {sorted(unknown)}")
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if current is None:
                return None
            values = _row_to_dict(current) | changes
            reindex = any(values[key] != current[key] for key in ("summary", "detail"))
            if reindex:
                values["search_tokens"] = build_search_tokens(f"{values['summary']} {values['detail']}")
                # A vector for the old text would keep recalling a corrected memory.
                values["embedding"] = changes.get("embedding")
            vector = values.pop("embedding")
            values["embedding_json"] = json.dumps(vector, allow_nan=False) if vector is not None else None
            row = conn.execute(
                """UPDATE memories SET kind=:kind, summary=:summary, detail=:detail,
                    search_tokens=:search_tokens, media_ref_key=:media_ref_key, importance=:importance,
                    embedding_json=:embedding_json, source_session_id=:source_session_id
                WHERE id=:id RETURNING *""", values,
            ).fetchone()
            if reindex:
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                self._index_memory(conn, row)
        return _row_to_dict(row)

    def delete_memory(self, memory_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            exists = conn.execute("SELECT 1 FROM memories WHERE id = ?", (memory_id,)).fetchone()
            if exists is None:
                return False
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return True

    def supersede(self, old_id: str, new_id: str) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if old_id == new_id:
                raise ValueError("A memory cannot supersede itself")
            cursor = conn.execute(
                """UPDATE memories SET superseded_by = ? WHERE id = ? AND persona_id = (
                    SELECT persona_id FROM memories WHERE id = ? AND superseded_by IS NULL
                )""", (new_id, old_id, new_id),
            )
            # Only an active target can be used, so there is no path back to old_id.
            if not cursor.rowcount:
                raise ValueError("Expected an active replacement from the same persona")

    def recall(
        self, persona_id: str, query: str, media_ref_key: str | None = None,
        query_embedding: list[float] | None = None, limit: int = 8,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        match_query = build_fts_match_query(query or "")
        with closing(self.db.connect()) as conn, conn:
            rows = conn.execute(
                "SELECT * FROM memories WHERE persona_id = ? AND superseded_by IS NULL",
                (persona_id,),
            ).fetchall()
            keyword_scores: dict[str, float] = {}
            if match_query:
                try:
                    fts_rows = conn.execute(
                        "SELECT memory_id, bm25(memories_fts) AS rank FROM memories_fts WHERE memories_fts MATCH ? AND persona_id = ?",
                        (match_query, persona_id),
                    ).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []
                raw = {row["memory_id"]: max(0.0, -float(row["rank"])) for row in fts_rows}
                maximum = max(raw.values(), default=0.0)
                if maximum:
                    keyword_scores = {key: value / maximum for key, value in raw.items()}
            scored: list[tuple[float, sqlite3.Row]] = []
            for row in rows:
                embedding = _json_value(row["embedding_json"], None)
                keyword = keyword_scores.get(row["id"], 0.0)
                vector = _cosine(query_embedding, embedding)
                recency = _recency(row["created_at"])
                importance = max(1, min(5, int(row["importance"]))) / 5.0
                media_boost = 1.0 if media_ref_key and row["media_ref_key"] == media_ref_key else 0.0
                score = keyword * 4.0 + vector * 3.0 + recency * 0.75 + importance * 0.8 + media_boost * 5.0
                scored.append((score, row))
            scored.sort(key=lambda item: (item[0], item[1]["created_at"], item[1]["id"]), reverse=True)
            chosen = [row for _, row in scored[:limit]]
            now = _now_iso()
            for row in chosen:
                conn.execute(
                    "UPDATE memories SET last_recalled_at = ?, recall_count = recall_count + 1 WHERE id = ?",
                    (now, row["id"]),
                )
            results = []
            for row in chosen:
                updated = conn.execute("SELECT * FROM memories WHERE id = ?", (row["id"],)).fetchone()
                results.append(_row_to_dict(updated))
        return results

    def append_message(
        self, persona_id: str, session_id: str, role: str, content: str,
        emotion: str | None = None, watch_session_id: str | None = None,
        playback_ms: int | None = None,
    ) -> dict[str, Any]:
        message_id = _new_id()
        with closing(self.db.connect()) as conn, conn:
            conn.execute(
                "INSERT INTO messages(id, persona_id, session_id, watch_session_id, role, content, emotion, playback_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (message_id, persona_id, session_id, watch_session_id, role, content, emotion, playback_ms),
            )
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        return dict(row)

    def list_messages(
        self, persona_id: str, session_id: str | None = None, unconsolidated_only: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        where = ["persona_id = ?"]
        params: list[Any] = [persona_id]
        if session_id is not None:
            where.append("session_id = ?")
            params.append(session_id)
        if unconsolidated_only:
            where.append("consolidated = 0")
        params.append(limit)
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                f"SELECT * FROM messages WHERE {' AND '.join(where)} ORDER BY rowid DESC LIMIT ?",
                params,
            ).fetchall()
        rows.reverse()
        return [dict(row) for row in rows]

    def mark_messages_consolidated(self, message_ids: list[str]) -> None:
        if not message_ids:
            return
        placeholders = ", ".join("?" for _ in message_ids)
        with closing(self.db.connect()) as conn, conn:
            conn.execute(f"UPDATE messages SET consolidated = 1 WHERE id IN ({placeholders})", message_ids)

    def upsert_taste_trait(
        self, persona_id: str, category: str, label: str, confidence: float = 0.7, evidence_delta: int = 1,
    ) -> dict[str, Any]:
        with closing(self.db.connect()) as conn, conn:
            return self._upsert_trait(conn, persona_id, category, label, confidence, evidence_delta)

    @staticmethod
    def _upsert_trait(
        conn: sqlite3.Connection, persona_id: str, category: str, label: str,
        confidence: float, evidence_delta: int,
    ) -> dict[str, Any]:
        row = conn.execute(
            """INSERT INTO taste_traits(id, persona_id, category, label, confidence, evidence_count)
            VALUES (?, ?, ?, ?, ?, max(0, ?))
            ON CONFLICT(persona_id, category, label) DO UPDATE SET
                confidence = max(confidence, excluded.confidence),
                evidence_count = max(0, evidence_count + ?), updated_at = CURRENT_TIMESTAMP
            RETURNING *""",
            (_new_id(), persona_id, category, label, max(0.0, min(1.0, float(confidence))),
             evidence_delta, evidence_delta),
        ).fetchone()
        return dict(row)

    def apply_consolidation(
        self, persona_id: str, session_id: str, message_ids: list[str],
        memories: list[dict], traits: list[dict], supersede_ids: set[str],
    ) -> int | None:
        """Apply one snapshot atomically; None means another worker claimed it first."""
        if not message_ids:
            return None
        with closing(self.db.connect()) as conn, conn:
            # Take the write lock only after all provider calls. A partial overlap
            # must leave the rest of this batch pending for the next extraction.
            placeholders = ", ".join("?" for _ in message_ids)
            claimed = conn.execute(
                f"""UPDATE messages SET consolidated = 1
                WHERE persona_id = ? AND session_id = ? AND consolidated = 0
                    AND id IN ({placeholders})""",
                (persona_id, session_id, *message_ids),
            )
            if claimed.rowcount != len(message_ids):
                conn.rollback()
                return None
            added = [
                self._insert_memory(conn, persona_id, source_session_id=session_id, **item)
                for item in memories
            ]
            superseded = 0
            if added and supersede_ids:
                # The model returns a flat list of ids, not one list per correction.
                superseded = conn.executemany(
                    """UPDATE memories SET superseded_by = ?
                    WHERE persona_id = ? AND id = ? AND superseded_by IS NULL""",
                    [(added[0]["id"], persona_id, old_id) for old_id in supersede_ids],
                ).rowcount
            for trait in traits:
                self._upsert_trait(conn, persona_id, **trait)
            return superseded

    def list_taste_traits(self, persona_id: str, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM taste_traits WHERE persona_id = ? ORDER BY confidence DESC, evidence_count DESC, updated_at DESC LIMIT ?",
                (persona_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_taste_trait(self, trait_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            cursor = conn.execute("DELETE FROM taste_traits WHERE id = ?", (trait_id,))
        return cursor.rowcount > 0

    @staticmethod
    def _check_watch_session(
        conn: sqlite3.Connection, persona_id: str, watch_session_id: str | None,
    ) -> None:
        if watch_session_id is not None and not conn.execute(
            "SELECT 1 FROM watch_sessions WHERE id = ? AND persona_id = ?",
            (watch_session_id, persona_id),
        ).fetchone():
            raise ValueError("Invalid watch session for this persona")

    def create_diary(
        self, persona_id: str, watch_session_id: str | None = None, media_ref: Any = None,
        title: str = "", episode_label: str | None = None, watched_date: str | date | None = None,
        summary: str = "", highlights: Any = None, user_rating: float | None = None,
        companion_rating: float | None = None, companion_review: str | None = None,
        snapshot_path: str | None = None, media_ref_json: Any = None, highlights_json: Any = None,
    ) -> dict[str, Any]:
        if media_ref is None:
            media_ref = media_ref_json if media_ref_json is not None else {}
        if highlights is None:
            highlights = highlights_json if highlights_json is not None else []
        if watched_date is None:
            watched_date = datetime.now(timezone.utc).date()
        if isinstance(watched_date, date):
            watched_date = watched_date.isoformat()
        media = media_ref if isinstance(media_ref, str) else json.dumps(media_ref, ensure_ascii=False)
        marks = highlights if isinstance(highlights, str) else json.dumps(highlights, ensure_ascii=False)
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._check_watch_session(conn, persona_id, watch_session_id)
            row = conn.execute(
                """INSERT INTO watch_diaries(
                    id, persona_id, watch_session_id, media_ref_json, title, episode_label, watched_date,
                    summary, highlights_json, user_rating, companion_rating, companion_review, snapshot_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *""",
                (_new_id(), persona_id, watch_session_id, media, title, episode_label, watched_date,
                 summary, marks, user_rating, companion_rating, companion_review, snapshot_path),
            ).fetchone()
        return _diary_to_dict(row)

    def list_diaries(self, persona_id: str, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM watch_diaries WHERE persona_id = ? ORDER BY watched_date DESC, created_at DESC, rowid DESC LIMIT ?",
                (persona_id, limit),
            ).fetchall()
        return [_diary_to_dict(row) for row in rows]

    def update_diary(
        self, diary_id: str, *, persona_id: str | None = None, **changes: Any,
    ) -> dict[str, Any] | None:
        allowed = {
            "watch_session_id", "media_ref", "media_ref_json", "title", "episode_label", "watched_date",
            "summary", "highlights", "highlights_json", "user_rating", "companion_rating",
            "companion_review", "snapshot_path",
        }
        if unknown := changes.keys() - allowed:
            raise ValueError(f"Unknown diary fields: {sorted(unknown)}")
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute("SELECT * FROM watch_diaries WHERE id = ?", (diary_id,)).fetchone()
            if current is None or (persona_id is not None and current["persona_id"] != persona_id):
                return None
            self._check_watch_session(conn, current["persona_id"], changes.get("watch_session_id"))
            values = dict(current)
            for key, value in changes.items():
                if key in ("media_ref", "media_ref_json", "highlights", "highlights_json"):
                    key = key.removesuffix("_json") + "_json"
                    if not isinstance(value, str):
                        value = json.dumps(value, ensure_ascii=False)
                elif key == "watched_date" and isinstance(value, date):
                    value = value.isoformat()
                values[key] = value
            row = conn.execute(
                """UPDATE watch_diaries SET watch_session_id=:watch_session_id,
                    media_ref_json=:media_ref_json, title=:title, episode_label=:episode_label,
                    watched_date=:watched_date, summary=:summary, highlights_json=:highlights_json,
                    user_rating=:user_rating, companion_rating=:companion_rating,
                    companion_review=:companion_review, snapshot_path=:snapshot_path
                WHERE id=:id RETURNING *""", values,
            ).fetchone()
        return _diary_to_dict(row)

    def delete_diary(self, diary_id: str, *, persona_id: str | None = None) -> bool:
        with closing(self.db.connect()) as conn, conn:
            cursor = conn.execute(
                "DELETE FROM watch_diaries WHERE id = ? AND (? IS NULL OR persona_id = ?)",
                (diary_id, persona_id, persona_id),
            )
        return cursor.rowcount > 0
