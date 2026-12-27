"""Local, attributed film evidence. Retrieval never bypasses the playback point."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import closing
from hashlib import sha256
from uuid import uuid4

from app.db.database import Database

from .film_types import FilmEntry, FilmNote, FilmPack, FilmPoint

_AUTO_PER_EPISODE = 12
_COLUMNS = "id, kind, topic, text, source, media_type, title, year, tmdb_id, season, episode, position_ms"

# Shared by import, replay suppression and retrieval. Missing years are not
# wildcards for title matches, and known year conflicts veto even a matching ID.
_SAME_WORK = """
    media_type = :media_type AND (
        (tmdb_id = :tmdb_id AND (year = :year OR year IS NULL OR :year IS NULL))
        OR ((tmdb_id IS NULL OR :tmdb_id IS NULL) AND title_key = :title_key AND year = :year)
    )
"""


def _scope(item: FilmPoint | FilmEntry) -> dict:
    work = item.work
    title = " ".join(unicodedata.normalize("NFKC", work.title).casefold().split()) if work else None
    return {
        "media_type": work.media_type if work else None,
        "title": work.title if work else None,
        "title_key": sha256(title.encode()).digest() if title is not None else None,
        "year": work.year if work else None,
        "tmdb_id": work.tmdb_id if work else None,
        "season": item.season,
        "episode": item.episode,
        "position_ms": item.position_ms,
    }


def _insert(conn: sqlite3.Connection, entry: FilmEntry, kind: str, params: dict) -> None:
    conn.execute(
        f"""INSERT INTO film_notes ({_COLUMNS}, title_key, pack_digest)
            VALUES (:id, :kind, :topic, :text, :source, :media_type, :title, :year, :tmdb_id,
                    :season, :episode, :position_ms, :title_key, :pack_digest)""",
        dict(params, id=uuid4().hex, kind=kind, topic=entry.topic, text=entry.text, source=entry.source),
    )


def _note(row: sqlite3.Row | dict) -> FilmNote:
    data = dict(row)
    work = {key: data.pop(key) for key in ("media_type", "title", "year", "tmdb_id")}
    return FilmNote(**data, work=work if work["media_type"] else None)


def _terms(query: str) -> list[str]:
    """Bounded overlapping pairs for unsegmented Chinese, plus Latin words."""
    query = unicodedata.normalize("NFKC", query).casefold().strip()
    query = re.sub(r"为什么|什么|怎么|如何|这个|那个|请问|是不是|是谁|意思", " ", query)
    terms = []
    for word in re.findall(r"[㐀-鿿]+|[a-z0-9]+", query):
        if word.isascii():
            if len(word) > 1 and word not in {"the", "is", "of", "in", "what", "why", "how"}:
                terms.append(word)
        elif len(query) == 1:
            terms.append(word)
        else:
            terms.extend(word[i:i + 2] for i in range(len(word) - 1))
    return list(dict.fromkeys(terms))[:48]


class FilmStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def import_pack(self, pack: FilmPack) -> int:
        added = 0
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for entry in pack.entries:
                params = _scope(entry)
                # Keep the original fingerprint across edits, never a second copy of the text.
                original = "\0".join((entry.topic, entry.text, entry.source))
                params["pack_digest"] = sha256(original.encode()).digest()
                duplicate = conn.execute(
                    f"""SELECT 1 FROM film_notes WHERE pack_digest = :pack_digest
                        AND season IS :season AND episode IS :episode AND position_ms IS :position_ms
                        AND ((media_type IS NULL AND :media_type IS NULL) OR ({_SAME_WORK})) LIMIT 1""",
                    params,
                ).fetchone()
                if not duplicate:
                    _insert(conn, entry, "pack", params)
                    added += 1
        return added

    def remember(self, entry: FilmEntry, kind: str) -> bool:
        if entry.work is None or kind not in ("clue", "extract"):
            return False
        params = _scope(entry)
        with closing(self.db.connect()) as conn, conn:
            # Reserve the point and write its evidence atomically, including across workers.
            conn.execute("BEGIN IMMEDIATE")
            count, seen = conn.execute(
                f"""SELECT count(*), max(position_ms = :position_ms) FROM film_auto_points
                    WHERE season = :season AND episode = :episode AND {_SAME_WORK}""",
                params,
            ).fetchone()
            if seen or count >= _AUTO_PER_EPISODE:
                return False
            conn.execute(
                """INSERT INTO film_auto_points
                       (media_type, title_key, year, tmdb_id, season, episode, position_ms)
                   VALUES (:media_type, :title_key, :year, :tmdb_id, :season, :episode, :position_ms)""",
                params,
            )
            _insert(conn, entry, kind, dict(params, pack_digest=None))
            return True

    def page(self, q: str, offset: int) -> tuple[list[FilmNote], int]:
        params = {"q": q.strip().lower(), "offset": max(0, offset)}
        where = """WHERE instr(lower(topic), :q) OR instr(lower(text), :q)
                   OR instr(lower(source), :q) OR instr(lower(title), :q)""" if params["q"] else ""
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN")  # Count and page share a snapshot, including empty pages.
            total = conn.execute(f"SELECT count(*) FROM film_notes {where}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM film_notes {where} ORDER BY rowid DESC LIMIT 30 OFFSET :offset",
                params,
            )
            return [_note(row) for row in rows], total

    def correct(self, note_id: str, text: str) -> FilmNote | None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(f"SELECT {_COLUMNS} FROM film_notes WHERE id = ?", (note_id,)).fetchone()
            if row is None:
                return None
            edited = _note(dict(row, kind="edited", text=text))
            conn.execute(
                "UPDATE film_notes SET text = ?, kind = 'edited', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (edited.text, note_id),
            )
            return edited

    def delete(self, note_id: str) -> bool:
        with closing(self.db.connect()) as conn, conn:
            return conn.execute("DELETE FROM film_notes WHERE id = ?", (note_id,)).rowcount == 1

    def field_notes(self, point: FilmPoint, topic: str) -> list[FilmNote]:
        """Two distinct curated values prove ambiguity, regardless of search rank."""
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                f"""SELECT {_COLUMNS} FROM film_notes
                    WHERE {_SAME_WORK} AND topic = :topic AND kind IN ('pack', 'edited')
                      AND (season, episode, position_ms) <= (:season, :episode, :position_ms)
                    GROUP BY text LIMIT 2""",
                dict(_scope(point), topic=topic),
            ).fetchall()
            return [_note(row) for row in rows]

    def search(
        self, point: FilmPoint | None, query: str, limit: int = 5, *, relevant_only: bool = False
    ) -> list[FilmNote]:
        if limit <= 0:
            return []
        terms = _terms(query)
        if relevant_only and not terms:
            return []
        params = {"terms": json.dumps(terms), "limit": limit, "relevant_only": relevant_only}
        scope = "media_type IS NULL"
        if point is not None:
            params.update(_scope(point))
            scope += f""" OR ({_SAME_WORK} AND
                (season, episode, position_ms) <= (:season, :episode, :position_ms))"""

        # Score only eligible notes in SQLite. Topic hits outrank incidental text;
        # only the default mode can fill empty slots with recent work evidence.
        with closing(self.db.connect()) as conn:
            rows = conn.execute(
                f"""WITH ranked AS (
                        SELECT {_COLUMNS}, rowid AS seq,
                            (SELECT sum(3 * (instr(lower(topic), value) > 0)
                                        + (instr(lower(text), value) > 0))
                             FROM json_each(:terms)) AS score
                        FROM film_notes WHERE {scope}
                    )
                    SELECT {_COLUMNS} FROM ranked
                    WHERE score > 0 OR (NOT :relevant_only AND media_type IS NOT NULL)
                    ORDER BY score DESC, season DESC, episode DESC, position_ms DESC, seq DESC
                    LIMIT :limit""",
                params,
            )
            return [_note(row) for row in rows]

    def model(self) -> str:
        with closing(self.db.connect()) as conn:
            return conn.execute("SELECT tag FROM film_model WHERE id = 1").fetchone()[0]

    def set_model(self, tag: str) -> None:
        with closing(self.db.connect()) as conn, conn:
            conn.execute("UPDATE film_model SET tag = ? WHERE id = 1", (tag,))
