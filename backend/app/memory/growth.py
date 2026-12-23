"""Natural relationship progression derived from actual shared activity."""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import closing
from typing import Any

from app.db.database import Database

_STAGE_ORDER = {"acquaintance": 0, "watch_buddy": 1, "close_friend": 2, "soulmate_critic": 3}
_MILESTONES = (
    ("first_memory", "第一条共同记忆", "沉淀了第一条长期记忆", lambda memories, titles, stage: memories >= 1),
    ("first_watch_complete", "第一次看完作品", "一起完成了第一部作品", lambda memories, titles, stage: titles >= 1),
    ("three_titles_buddy", "三部固定搭子", "共同看完三部作品，成为固定搭子", lambda memories, titles, stage: _STAGE_ORDER[stage] >= 1 or titles >= 3),
    ("ten_titles_friend", "十部默契老友", "共同看完十部作品，默契成为老友", lambda memories, titles, stage: _STAGE_ORDER[stage] >= 2 or titles >= 10),
)


class BondEngine:
    def __init__(self, db: Database) -> None:
        self.db = db

    def record_watch_progress(self, persona_id: str, added_minutes: int = 0, completed_delta: int = 0) -> dict[str, Any]:
        minutes = max(0, int(added_minutes))
        completed = max(0, int(completed_delta))
        with closing(self.db.connect()) as conn, conn:
            row = conn.execute("SELECT id FROM personas WHERE id = ?", (persona_id,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown persona: {persona_id}")
            conn.execute(
                "UPDATE personas SET total_watch_minutes = total_watch_minutes + ?, completed_titles_count = completed_titles_count + ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (minutes, completed, persona_id),
            )
        return self.evaluate(persona_id)

    def evaluate(self, persona_id: str) -> dict[str, Any]:
        with closing(self.db.connect()) as conn, conn:
            persona = conn.execute(
                "SELECT id, bond_stage, total_watch_minutes, completed_titles_count FROM personas WHERE id = ?",
                (persona_id,),
            ).fetchone()
            if persona is None:
                raise ValueError(f"Unknown persona: {persona_id}")
            active_memory_count = conn.execute(
                "SELECT COUNT(*) FROM memories WHERE persona_id = ? AND superseded_by IS NULL",
                (persona_id,),
            ).fetchone()[0]
            minutes = int(persona["total_watch_minutes"])
            titles = int(persona["completed_titles_count"])
            if (titles >= 25 or minutes >= 1500) and active_memory_count >= 120:
                stage = "soulmate_critic"
            elif (titles >= 10 or minutes >= 600) and active_memory_count >= 50:
                stage = "close_friend"
            elif (titles >= 3 or minutes >= 180) and active_memory_count >= 15:
                stage = "watch_buddy"
            else:
                stage = "acquaintance"
            conn.execute(
                "UPDATE personas SET bond_stage = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (stage, persona_id),
            )
            previous_codes = {row[0] for row in conn.execute(
                "SELECT code FROM bond_milestones WHERE persona_id = ?", (persona_id,),
            )}
            newly_unlocked: list[dict[str, Any]] = []
            for code, title, description, predicate in _MILESTONES:
                if code in previous_codes or not predicate(active_memory_count, titles, stage):
                    continue
                milestone_id = str(uuid.uuid4())
                conn.execute(
                    "INSERT INTO bond_milestones(id, persona_id, code, title, description) VALUES (?, ?, ?, ?, ?)",
                    (milestone_id, persona_id, code, title, description),
                )
                row = conn.execute("SELECT * FROM bond_milestones WHERE id = ?", (milestone_id,)).fetchone()
                newly_unlocked.append(dict(row))
            milestones = [dict(row) for row in conn.execute(
                "SELECT * FROM bond_milestones WHERE persona_id = ? ORDER BY achieved_at ASC, code ASC",
                (persona_id,),
            )]
        return {
            "persona_id": persona_id,
            "bond_stage": stage,
            "total_watch_minutes": minutes,
            "completed_titles_count": titles,
            "active_memory_count": int(active_memory_count),
            "milestones": milestones,
            "newly_unlocked": newly_unlocked,
        }
