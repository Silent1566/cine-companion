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

from .tokenizer import build_fts_match_query, build_search_tokens, search_terms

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


def _row_to_dict(row: sqlite3.Row, *, include_embedding: bool = True) -> dict[str, Any]:
    result = dict(row)
    vector = result.pop("embedding_json", None)
    result["embedding"] = _json_value(vector) if include_embedding else None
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


def _recall_candidates(
    conn: sqlite3.Connection, persona_id: str, match_query: str, media_ref_key: str | None,
    with_vectors: bool, limit: int,
) -> tuple[dict[str, sqlite3.Row], dict[str, float]]:
    """Merge bounded, independently selected pools so older exact hits stay eligible."""
    columns = "m.id, m.created_at, m.importance, m.media_ref_key"
    if with_vectors:
        columns += ", m.embedding_json"
    active = "m.persona_id = ? AND m.superseded_by IS NULL"
    base = f"SELECT {columns} FROM memories AS m WHERE {active}"
    priority = " ORDER BY m.importance DESC, m.created_at DESC, m.rowid DESC LIMIT ?"
    candidates = {
        row["id"]: row for row in conn.execute(base + priority, (persona_id, max(48, limit * 6)))
    }
    if media_ref_key:
        matches = conn.execute(
            base + " AND m.media_ref_key = ?" + priority,
            (persona_id, media_ref_key, max(32, limit * 4)),
        )
        candidates.update((row["id"], row) for row in matches)
    if with_vectors:
        recent = conn.execute(
            base + " AND m.embedding_json IS NOT NULL ORDER BY m.created_at DESC, m.rowid DESC LIMIT ?",
            (persona_id, max(64, limit * 8)),
        )
        candidates.update((row["id"], row) for row in recent)

    keyword_scores = {}
    if match_query:
        fts_limit = max(64, limit * 8)
        hits = conn.execute(
            f"""SELECT {columns}, bm25(memories_fts) AS score FROM memories_fts
            JOIN memories AS m ON m.id = memories_fts.memory_id
            WHERE memories_fts MATCH ? AND {active}
            ORDER BY score LIMIT ?""",
            (match_query, persona_id, fts_limit),
        )
        for row in hits:
            candidates[row["id"]] = row
            keyword_scores[row["id"]] = -row["score"]

        # The FTS cap limits discovery, not scoring of hits from the other pools.
        unscored = candidates.keys() - keyword_scores.keys()
        if len(keyword_scores) == fts_limit and unscored:
            placeholders = ", ".join("?" for _ in unscored)
            extra_hits = conn.execute(
                f"""SELECT memory_id, bm25(memories_fts) FROM memories_fts
                WHERE memories_fts MATCH ? AND persona_id = ? AND memory_id IN ({placeholders})""",
                (match_query, persona_id, *unscored),
            )
            for memory_id, score in extra_hits:
                keyword_scores[memory_id] = -score

        maximum = max(keyword_scores.values(), default=0.0)
        if maximum:
            keyword_scores = {key: value / maximum for key, value in keyword_scores.items()}
    return candidates, keyword_scores


class MemoryStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        with closing(db.connect()) as conn, conn:
            # Claim this Python data migration in the same transaction as both indexes.
            migration = conn.execute(
                "INSERT INTO schema_migrations(version) VALUES ('memory_search_tokens_v2') "
                "ON CONFLICT(version) DO NOTHING"
            )
            if migration.rowcount:
                conn.create_function("memory_tokens", 1, build_search_tokens)
                conn.execute(
                    "UPDATE memories SET search_tokens = memory_tokens(summary || ' ' || detail)"
                )
                conn.execute("DELETE FROM memories_fts")
                conn.execute(
                    """INSERT INTO memories_fts(memory_id, persona_id, summary, detail, search_tokens)
                    SELECT id, persona_id, summary, detail, search_tokens
                    FROM memories WHERE superseded_by IS NULL"""
                )
            # Older writers may still leave inactive documents affecting BM25 scores.
            elif conn.execute("SELECT 1 FROM memories WHERE superseded_by IS NOT NULL LIMIT 1").fetchone():
                conn.execute(
                    """DELETE FROM memories_fts WHERE memory_id IN (
                        SELECT id FROM memories WHERE superseded_by IS NOT NULL
                    )"""
                )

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
            if include_superseded:
                # Archived records retain their tokens but must not affect FTS document counts.
                terms = search_terms(query)
                if not terms:
                    return []
                term_match = "instr(' ' || m.search_tokens || ' ', ?) > 0"
                where.append("(" + " OR ".join([term_match] * len(terms)) + ")")
                params.extend(f" {term} " for term in terms)
            else:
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
            if reindex and row["superseded_by"] is None:
                conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                self._index_memory(conn, row)
        return _row_to_dict(row)

    def delete_memory(self, memory_id: str) -> bool:
        """Bypass intermediate replacements; deleting a terminal one restores its direct predecessors."""
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            target = conn.execute(
                "SELECT superseded_by FROM memories WHERE id = ?", (memory_id,),
            ).fetchone()
            if target is None:
                return False
            if target["superseded_by"] is not None:
                conn.execute(
                    "UPDATE memories SET superseded_by = ? WHERE superseded_by = ?",
                    (target["superseded_by"], memory_id),
                )
            else:
                # Explicitly restore only direct predecessors, so we can reindex their latest text.
                restored = conn.execute(
                    """UPDATE memories SET superseded_by = NULL WHERE superseded_by = ?
                    RETURNING id, persona_id, summary, detail, search_tokens""", (memory_id,),
                )
                for row in restored:
                    self._index_memory(conn, row)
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
            conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (old_id,))

    def recall(
        self, persona_id: str, query: str, media_ref_key: str | None = None,
        query_embedding: list[float] | None = None, limit: int = 8,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        match_query = build_fts_match_query(query or "")
        with closing(self.db.connect()) as conn, conn:
            candidates, keyword_scores = _recall_candidates(
                conn, persona_id, match_query, media_ref_key, query_embedding is not None, limit,
            )
            scored: list[tuple[float, sqlite3.Row]] = []
            for row in candidates.values():
                embedding = _json_value(row["embedding_json"]) if query_embedding is not None else None
                keyword = keyword_scores.get(row["id"], 0.0)
                vector = _cosine(query_embedding, embedding)
                recency = _recency(row["created_at"])
                importance = max(1, min(5, int(row["importance"]))) / 5.0
                media_boost = 1.0 if media_ref_key and row["media_ref_key"] == media_ref_key else 0.0
                score = keyword * 4.0 + vector * 3.0 + recency * 0.75 + importance * 0.8 + media_boost * 5.0
                scored.append((score, row))
            scored.sort(key=lambda item: (item[0], item[1]["created_at"], item[1]["id"]), reverse=True)
            # Scoring reads need no write lock. Revalidate each candidate after
            # taking it, falling back to the next hit if a concurrent edit won.
            conn.execute("BEGIN IMMEDIATE")
            now = _now_iso()
            results = []
            for _, row in scored:
                updated = conn.execute(
                    """UPDATE memories SET last_recalled_at = ?, recall_count = recall_count + 1
                    WHERE id = ? AND persona_id = ? AND superseded_by IS NULL RETURNING *""",
                    (now, row["id"], persona_id),
                ).fetchone()
                if updated is not None:
                    results.append(_row_to_dict(updated, include_embedding=query_embedding is not None))
                    if len(results) == limit:
                        break
        return results

    def append_message(
        self, persona_id: str, session_id: str, role: str, content: str,
        emotion: str | None = None, watch_session_id: str | None = None,
        playback_ms: int | None = None,
    ) -> dict[str, Any]:
        message_id = _new_id()
        with closing(self.db.connect()) as conn, conn:
            self._check_watch_session(conn, persona_id, watch_session_id)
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
        memories: list[tuple[dict, set[str]]], traits: list[dict],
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
            superseded = 0
            for item, targets in memories:
                added = self._insert_memory(conn, persona_id, source_session_id=session_id, **item)
                for old_id in targets:
                    changed = conn.execute(
                        """UPDATE memories SET superseded_by = ?
                        WHERE persona_id = ? AND id = ? AND superseded_by IS NULL""",
                        (added["id"], persona_id, old_id),
                    )
                    if changed.rowcount:
                        conn.execute("DELETE FROM memories_fts WHERE memory_id = ?", (old_id,))
                        superseded += 1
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
