"""Personalized recommendations and user/companion rating comparisons."""

from __future__ import annotations

import json
import logging
import math
import re
import uuid
from contextlib import closing

from app.cine.adapters import CineCatalogService, _json
from app.db.database import Database
from app.llm.router import LLMClient
from app.memory.store import MemoryStore
from app.schemas.common import MediaRef

logger = logging.getLogger(__name__)


class CineRecommender:
    def __init__(self, db: Database, memory_store: MemoryStore, catalog: CineCatalogService, llm: LLMClient) -> None:
        self.db, self.memory_store, self.catalog, self.llm = db, memory_store, catalog, llm

    def _persona(self, persona_id: str) -> dict:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM personas WHERE id=?", (persona_id,)).fetchone()
        if row is None:
            raise ValueError("Persona not found")
        return dict(row)

    def _excluded_media(self) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [self._row_item(row) for row in conn.execute(
                "SELECT * FROM media_items WHERE watch_status IN ('watched','dropped')")]

    @staticmethod
    def _available(item: dict, excluded: list[dict]) -> bool:
        if item.get("watch_status") in ("watched", "dropped"):
            return False
        def titles(media):
            return {re.sub(r"\W+", "", str(media.get(key) or "").casefold())
                    for key in ("title", "original_title") if media.get(key)}
        names = titles(item)
        for blocked in excluded:
            if item.get("media_key") == blocked["media_key"]:
                return False
            if item.get("media_type") != blocked["media_type"]:
                continue
            same_id = any(item.get(key) is not None and item.get(key) == blocked.get(key)
                          for key in ("tmdb_id", "imdb_id", "douban_id"))
            compatible_year = item.get("year") is None or blocked.get("year") is None or item["year"] == blocked["year"]
            if same_id or compatible_year and names & titles(blocked):
                return False
        return True

    async def recommend(self, persona_id: str, mood_prompt: str, limit: int = 5) -> list[dict]:
        persona = self._persona(persona_id)
        limit = max(1, min(int(limit), 5))
        traits = self.memory_store.list_taste_traits(persona_id, limit=100)
        with closing(self.db.connect()) as conn:
            past_rows = conn.execute("""SELECT r.user_score,r.user_note,r.season,r.episode,m.title,m.media_key
                FROM user_ratings r JOIN media_items m ON m.media_key=r.media_key
                WHERE r.persona_id=? ORDER BY r.updated_at DESC LIMIT 20""", (persona_id,)).fetchall()
            local_rows = conn.execute("SELECT * FROM media_items WHERE watch_status NOT IN ('watched','dropped') ORDER BY updated_at DESC LIMIT 100").fetchall()
        excluded = self._excluded_media()
        candidates = {}
        for item in [*[self._row_item(row) for row in local_rows], *await self.catalog.search(mood_prompt)]:
            if item.get("media_key") and self._available(item, excluded):
                candidates[item["media_key"]] = item
        pool = list(candidates.values())
        if not pool:
            return []
        past = [dict(row) for row in past_rows]
        messages = [
            {"role": "system", "content": (persona["system_persona"] or persona["name"]) +
                "\n仅推荐候选池中的未看作品。JSON 格式：{recommendations:[{media_key,title,media_type,year,reason,comparison,caution,external_ratings}]}。"
                "reason 结合用户品味，comparison 对比过往评分作品，caution 提示雷点但不剧透。"},
            {"role": "user", "content": json.dumps({"mood_prompt": mood_prompt, "limit": limit,
                "taste_traits": traits, "recent_ratings": past, "candidate_pool": pool,
                "excluded_media": excluded}, ensure_ascii=False)},
        ]
        cards = None
        try:
            raw = await self.llm.complete("chat", messages, json_mode=True)
            payload = json.loads(raw)
            proposed = payload.get("recommendations", payload.get("items", [])) if isinstance(payload, dict) else payload
            if isinstance(proposed, list):
                cards = []
                for choice in proposed:
                    if not isinstance(choice, dict):
                        continue
                    item = candidates.get(choice.get("media_key"))
                    if item is None or item.get("watch_status") in ("watched", "dropped"):
                        continue
                    card = {"title": item["title"], "media_key": item["media_key"],
                            "media_type": item["media_type"], "year": item.get("year"),
                            "reason": str(choice.get("reason", "")),
                            "comparison": str(choice.get("comparison", "")),
                            "caution": str(choice.get("caution", "")),
                            "external_ratings": item.get("external_ratings", {})}
                    if not any(other["media_key"] == card["media_key"] for other in cards):
                        cards.append(card)
        except Exception:
            logger.warning("Cinema recommendation generation failed; using candidate fallback", exc_info=True)
        if not cards:
            cards = [{"title": item["title"], "media_key": item["media_key"], "media_type": item["media_type"],
                      "year": item.get("year"), "reason": "符合你的观影偏好，可作为今晚的候选。",
                      "comparison": "", "caution": "", "external_ratings": item.get("external_ratings", {})}
                     for item in pool]
        excluded = self._excluded_media()
        return [card for card in cards if self._available(candidates[card["media_key"]], excluded)][:limit]

    @staticmethod
    def _row_item(row) -> dict:
        item = dict(row)
        item["genres"] = _json(item.pop("genres_json", None), [])
        item["external_ratings"] = _json(item.pop("external_ratings_json", None), {})
        item["source_ref"] = _json(item.pop("source_ref_json", None), None)
        return item

    async def submit_rating(self, persona_id: str, media_ref: MediaRef, user_score: float, user_note: str = "",
                            season: int | None = None, episode: int | None = None) -> dict:
        try:
            score = float(user_score)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("User score must be finite, between 0 and 10, in half-point increments") from exc
        if not math.isfinite(score) or not 0 <= score <= 10 or abs(score * 2 - round(score * 2)) > 1e-9:
            raise ValueError("User score must be finite, between 0 and 10, in half-point increments")
        self._persona(persona_id)
        season = media_ref.season if season is None else season
        episode = media_ref.episode if episode is None else episode
        stored = self.catalog.ensure_media(media_ref)
        media_ref = media_ref.model_copy(update={"media_key": stored["media_key"]})
        persona = self._persona(persona_id)
        traits = self.memory_store.list_taste_traits(persona_id, limit=100)
        with closing(self.db.connect()) as conn:
            past = [dict(row) for row in conn.execute("""SELECT r.user_score,r.user_note,r.season,r.episode,m.title
                FROM user_ratings r JOIN media_items m ON m.media_key=r.media_key
                WHERE r.persona_id=? ORDER BY r.updated_at DESC LIMIT 20""", (persona_id,))]
        input_data = {"persona": {"name": persona["name"], "system_persona": persona["system_persona"],
                      "speaking_style": persona["speaking_style"]}, "taste_traits": traits,
                      "recent_ratings": past, "media": stored, "user_score": score,
                      "user_note": user_note, "season": season, "episode": episode}
        companion_score, companion_note = None, ""
        try:
            raw = await self.llm.complete("chat", [{"role": "system", "content": "为作品生成 companion_score (0-10) 和 companion_note，并只返回 JSON。"},
                {"role": "user", "content": json.dumps(input_data, ensure_ascii=False)}], json_mode=True)
            result = json.loads(raw)
            if isinstance(result, dict):
                proposed = float(result["companion_score"])
                if math.isfinite(proposed):
                    companion_score = min(10.0, max(0.0, proposed))
                companion_note = str(result.get("companion_note", ""))
        except Exception:
            logger.warning("Companion rating generation failed", exc_info=True)
        with closing(self.db.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT id,created_at,user_score FROM user_ratings WHERE persona_id=? AND media_key=?
                AND season IS ? AND episode IS ?""", (persona_id, media_ref.media_key, season, episode)).fetchone()
            previous_score = row["user_score"] if row else None
            if row:
                rating_id = row["id"]
                conn.execute("""UPDATE user_ratings SET user_score=?,user_note=?,companion_score=?,companion_note=?,
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                    (score, user_note, companion_score, companion_note, rating_id))
            else:
                rating_id = str(uuid.uuid4())
                conn.execute("""INSERT INTO user_ratings(id,persona_id,media_key,season,episode,user_score,user_note,companion_score,companion_note)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (rating_id, persona_id, media_ref.media_key, season, episode, score, user_note, companion_score, companion_note))
        if stored["genres"]:
            def category(value):
                return "genre_like" if value is not None and value >= 8 else "genre_dislike" if value is not None and value <= 4 else None
            old_category, new_category = category(previous_score), category(score)
            if old_category != new_category:
                for genre in set(map(str, stored["genres"])):
                    if old_category:
                        trait = self.memory_store.upsert_taste_trait(persona_id, old_category, genre, evidence_delta=-1)
                        if trait["evidence_count"] == 0:
                            self.memory_store.delete_taste_trait(trait["id"])
                    if new_category:
                        self.memory_store.upsert_taste_trait(persona_id, new_category, genre,
                                                            confidence=0.8 if score >= 9 else 0.7, evidence_delta=1)
        result = next(item for item in self.list_ratings(persona_id=persona_id, media_key=media_ref.media_key)
                      if item["id"] == rating_id)
        return result

    def list_ratings(self, persona_id: str | None = None, media_key: str | None = None,
                     limit: int = 100) -> list[dict]:
        clauses, params = [], []
        if persona_id is not None:
            clauses.append("r.persona_id=?")
            params.append(persona_id)
        if media_key is not None:
            clauses.append("r.media_key=?")
            params.append(media_key)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(0, min(int(limit), 1000)))
        with closing(self.db.connect()) as conn:
            rows = conn.execute(f"SELECT r.*,m.title,m.external_ratings_json,m.media_type,m.original_title,m.year,m.tmdb_id,m.imdb_id,m.douban_id,m.source_ref_json FROM user_ratings r JOIN media_items m ON m.media_key=r.media_key{where} ORDER BY r.updated_at DESC,r.id LIMIT ?", params).fetchall()
        output = []
        for row in rows:
            card = dict(row)
            card["external_ratings"] = _json(card.pop("external_ratings_json", None), {})
            card["media_ref"] = {key: card.get(key) for key in
                                 ("media_key", "media_type", "title", "original_title", "year", "tmdb_id", "imdb_id", "douban_id", "season", "episode")}
            card["media_ref"]["source_ref"] = _json(card.pop("source_ref_json", None), None)
            output.append(card)
        return output
