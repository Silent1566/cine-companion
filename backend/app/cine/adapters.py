"""Independent metadata providers and persistent media catalog."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
from contextlib import AbstractAsyncContextManager, closing, nullcontext
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from app.db.database import Database
from app.llm.router import ModelRouter
from app.schemas.common import MediaRef

logger = logging.getLogger(__name__)
_DOUBAN_URL = "https://movie.douban.com/j/subject_suggest"
_MEDIA_TYPES = {"movie", "tv"}


class MediaSearchAdapter(Protocol):
    async def search(self, query: str, media_type: str | None = None) -> list[dict]: ...


class _HttpAdapter:
    def __init__(self, http_client: httpx.AsyncClient | None) -> None:
        self.http_client = http_client

    def _http(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        return nullcontext(self.http_client) if self.http_client is not None else httpx.AsyncClient(timeout=8.0)


class TmdbAdapter(_HttpAdapter):
    def __init__(self, router: ModelRouter, http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(http_client)
        self.router = router

    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        if media_type is not None and media_type not in _MEDIA_TYPES:
            return []
        cfg = self.router.get_configured_slot("tmdb")
        api_key = (cfg.api_key if cfg else "") or os.getenv("TMDB_API_KEY", "")
        if not api_key:
            return []
        base = cfg.base_url.rstrip("/") if cfg and cfg.base_url else "https://api.themoviedb.org/3"
        endpoint = media_type or "multi"
        params, headers = {"query": query}, {"Accept": "application/json"}
        if api_key.count(".") == 2 or (cfg and cfg.options.get("auth") == "bearer"):
            headers["Authorization"] = f"Bearer {api_key}"
        else:
            params["api_key"] = api_key
        try:
            async with self._http() as client:
                response = await client.get(f"{base}/search/{endpoint}", params=params,
                                            headers=headers, timeout=8.0)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            logger.warning("TMDB search failed; metadata is unavailable")
            return []
        results = payload.get("results", []) if isinstance(payload, dict) else []
        output = []
        for item in results if isinstance(results, list) else []:
            if not isinstance(item, dict):
                continue
            kind = (item.get("media_type") or media_type or "movie") if endpoint == "multi" else endpoint
            title, raw_id = item.get("title") or item.get("name"), item.get("id")
            if kind not in _MEDIA_TYPES or not title or raw_id is None:
                continue
            try:
                media_id = int(raw_id)
            except (ValueError, TypeError):
                continue
            release = item.get("release_date") or item.get("first_air_date") or ""
            poster = item.get("poster_path")
            row = {"media_key": f"tmdb:{kind}:{media_id}", "media_type": kind, "title": str(title),
                   "tmdb_id": media_id, "year": int(str(release)[:4]) if str(release)[:4].isdigit() else None,
                   "poster_url": f"https://image.tmdb.org/t/p/w500{poster}" if poster else None,
                   "genres": item.get("genre_ids", []) if isinstance(item.get("genre_ids", []), list) else []}
            original = item.get("original_title") or item.get("original_name")
            if original:
                row["original_title"] = str(original)
            try:
                score = float(item["vote_average"])
            except (KeyError, ValueError, TypeError):
                score = None
            if score is not None and math.isfinite(score):
                row["external_ratings"] = {"tmdb": score}
            output.append(row)
        return output


class DoubanAdapter(_HttpAdapter):
    def __init__(self, router: ModelRouter, http_client: httpx.AsyncClient | None = None) -> None:
        super().__init__(http_client)
        self.router = router

    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        if media_type is not None and media_type not in _MEDIA_TYPES:
            return []
        cfg = self.router.get_configured_slot("douban")
        base = cfg.base_url.rstrip("/") if cfg and cfg.base_url else _DOUBAN_URL
        url = base if base.endswith("/j/subject_suggest") else f"{base}/j/subject_suggest"
        try:
            async with self._http() as client:
                response = await client.get(url, params={"q": query},
                    headers={"User-Agent": "CineCompanion/0.1 (+metadata search)", "Accept": "application/json"},
                    timeout=8.0)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError):
            logger.warning("Douban search failed", exc_info=True)
            return []
        items = payload if isinstance(payload, list) else (payload.get("subjects", payload.get("results", []))
                                                            if isinstance(payload, dict) else [])
        output = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            raw_id, title = item.get("id", item.get("douban_id")), item.get("title") or item.get("name")
            if raw_id is None or not title:
                continue
            kind = item.get("type", item.get("media_type", media_type or "movie"))
            kind = "tv" if kind in ("tv", "tv_series", "tv show", "tv_show") else kind
            kind = "movie" if kind in ("movie", "film") else kind
            if kind not in _MEDIA_TYPES or (media_type and kind != media_type):
                continue
            match = re.search(r"\d{4}", str(item.get("year") or item.get("pubdate") or ""))
            score = item.get("rating", item.get("score"))
            if isinstance(score, dict):
                score = score.get("average", score.get("value"))
            row = {"media_key": f"douban:{kind}:{quote(str(raw_id), safe='')}", "media_type": kind,
                   "title": str(title), "douban_id": str(raw_id),
                   "year": int(match.group()) if match else None}
            original = item.get("sub_title") or item.get("original_title")
            poster = item.get("cover") or item.get("img") or item.get("poster_url")
            if isinstance(poster, dict):
                poster = poster.get("normal") or poster.get("url")
            if original:
                row["original_title"] = str(original)
            if isinstance(poster, str) and poster:
                row["poster_url"] = poster
            try:
                numeric_score = float(score) if score is not None else None
            except (ValueError, TypeError):
                numeric_score = None
            if numeric_score is not None and math.isfinite(numeric_score):
                row["external_ratings"] = {"douban": numeric_score}
            output.append(row)
        return output


def _json(value: str | None, fallback: Any) -> Any:
    try:
        return json.loads(value) if value else fallback
    except (json.JSONDecodeError, TypeError):
        return fallback


def _item(row: Any) -> dict:
    result = dict(row)
    result["genres"] = _json(result.pop("genres_json", None), [])
    result["external_ratings"] = _json(result.pop("external_ratings_json", None), {})
    result["source_ref"] = _json(result.pop("source_ref_json", None), None)
    return result


class CineCatalogService:
    def __init__(self, db: Database, tmdb: MediaSearchAdapter | None = None,
                 douban: MediaSearchAdapter | None = None) -> None:
        self.db, self.tmdb, self.douban = db, tmdb, douban

    async def search(self, query: str, media_type: str | None = None) -> list[dict]:
        if media_type is not None and media_type not in _MEDIA_TYPES:
            return []
        adapters = [adapter for adapter in (self.tmdb, self.douban) if adapter is not None]
        batches = await asyncio.gather(*(adapter.search(query, media_type) for adapter in adapters),
                                       return_exceptions=True)
        external = []
        for adapter, batch in zip(adapters, batches):
            if isinstance(batch, Exception):
                logger.warning("Cinema metadata adapter %s failed: %s", type(adapter).__name__, batch)
            elif isinstance(batch, list):
                external.extend(row for row in batch if isinstance(row, dict))
        if not external:
            with closing(self.db.connect()) as conn:
                pattern = f"%{query.casefold()}%"
                rows = conn.execute("SELECT * FROM media_items WHERE lower(title) LIKE ? OR lower(COALESCE(original_title, '')) LIKE ? ORDER BY updated_at DESC LIMIT 100",
                                    (pattern, pattern)).fetchall()
            return [_item(row) for row in rows if (media_type is None or row["media_type"] == media_type)
                    and query.casefold() in f"{row['title']} {row['original_title'] or ''}".casefold()]
        merged, keys, titles = [], {}, {}
        for row in external:
            kind, title, key = row.get("media_type"), row.get("title"), row.get("media_key")
            if kind not in _MEDIA_TYPES or not title or not key or (media_type and kind != media_type):
                continue
            try:
                year = int(row["year"]) if row.get("year") is not None else None
            except (ValueError, TypeError):
                year = None
            identity = (kind, re.sub(r"\W+", "", title.casefold()), year)
            index = keys.get(key, titles.get(identity))
            row = {**row, "year": year, "external_ratings": row.get("external_ratings", {})}
            if index is None:
                index = len(merged)
                merged.append(row)
            else:
                prior = merged[index]
                merged[index] = {**row, **prior,
                                 **{name: prior.get(name) or row.get(name) for name in (
                                     "tmdb_id", "imdb_id", "douban_id", "original_title", "poster_url", "source_ref")
                                     if prior.get(name) or row.get(name)},
                                 "external_ratings": {**row["external_ratings"], **prior.get("external_ratings", {})},
                                 "genres": prior.get("genres") or row.get("genres", [])}
            keys[key] = keys[merged[index]["media_key"]] = index
            titles[identity] = index
        result = []
        for row in merged:
            try:
                media = MediaRef.model_validate(row)
            except (ValueError, TypeError):
                logger.warning("Discarding invalid cinema search result")
                continue
            previous = self._existing(media)
            status = previous["watch_status"] if previous else "none"
            result.append(self.upsert_media_status(media, status, row.get("external_ratings"),
                                                    row.get("poster_url"), row.get("genres") or None))
        return result

    def _existing(self, media: MediaRef) -> dict | None:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM media_items WHERE media_key=?", (media.media_key,)).fetchone()
            if row is None and media.year is not None:
                row = conn.execute("SELECT * FROM media_items WHERE lower(title)=lower(?) AND year IS ? AND media_type=? ORDER BY updated_at DESC LIMIT 1",
                                   (media.title, media.year, media.media_type)).fetchone()
        return _item(row) if row is not None else None

    def ensure_media(self, media_ref: MediaRef) -> dict:
        """Find or insert metadata without resetting a canonical item's status."""
        existing = self._existing(media_ref)
        return self.upsert_media_status(media_ref, existing["watch_status"] if existing else "none")

    def upsert_media_status(self, media_ref: MediaRef, watch_status: str,
                            external_ratings: dict | None = None, poster_url: str | None = None,
                            genres: list[str] | None = None) -> dict:
        if watch_status not in ("none", "watchlist", "watching", "watched", "dropped"):
            raise ValueError("Invalid watch status")
        existing = self._existing(media_ref)
        key = existing["media_key"] if existing else media_ref.media_key
        ratings = {**(existing or {}).get("external_ratings", {}), **(external_ratings or {})}
        if existing:
            media_ref = media_ref.model_copy(update={
                "media_key": key, "tmdb_id": media_ref.tmdb_id or existing.get("tmdb_id"),
                "imdb_id": media_ref.imdb_id or existing.get("imdb_id"),
                "douban_id": media_ref.douban_id or existing.get("douban_id"),
                "original_title": media_ref.original_title or existing.get("original_title"),
                "year": media_ref.year if media_ref.year is not None else existing.get("year")})
            poster_url = poster_url or existing.get("poster_url")
            genres = genres if genres is not None else existing.get("genres", [])
        with closing(self.db.connect()) as conn, conn:
            conn.execute("""INSERT INTO media_items(media_key,tmdb_id,imdb_id,douban_id,media_type,title,original_title,year,poster_url,genres_json,external_ratings_json,watch_status,source_ref_json)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(media_key) DO UPDATE SET
              tmdb_id=excluded.tmdb_id,imdb_id=excluded.imdb_id,douban_id=excluded.douban_id,media_type=excluded.media_type,title=excluded.title,
              original_title=COALESCE(excluded.original_title,media_items.original_title),year=COALESCE(excluded.year,media_items.year),
              poster_url=COALESCE(excluded.poster_url,media_items.poster_url),genres_json=excluded.genres_json,external_ratings_json=excluded.external_ratings_json,
              watch_status=excluded.watch_status,source_ref_json=COALESCE(excluded.source_ref_json,media_items.source_ref_json),
              updated_at=CURRENT_TIMESTAMP""",
                (media_ref.media_key, media_ref.tmdb_id, media_ref.imdb_id, media_ref.douban_id, media_ref.media_type,
                 media_ref.title, media_ref.original_title, media_ref.year, poster_url,
                 json.dumps(genres or [], ensure_ascii=False), json.dumps(ratings, ensure_ascii=False), watch_status,
                 media_ref.source_ref.model_dump_json() if media_ref.source_ref is not None else None))
            return _item(conn.execute("SELECT * FROM media_items WHERE media_key=?", (key,)).fetchone())

    def get_media(self, media_key: str) -> dict | None:
        with closing(self.db.connect()) as conn:
            row = conn.execute("SELECT * FROM media_items WHERE media_key=?", (media_key,)).fetchone()
        return _item(row) if row is not None else None

    def list_media(self, watch_status: str | None = None, limit: int = 100) -> list[dict]:
        if watch_status is not None and watch_status not in ("none", "watchlist", "watching", "watched", "dropped"):
            raise ValueError("Invalid watch status")
        with closing(self.db.connect()) as conn:
            query = "SELECT * FROM media_items" + (" WHERE watch_status=?" if watch_status else "") + " ORDER BY updated_at DESC,media_key LIMIT ?"
            args = (watch_status, max(0, min(limit, 1000))) if watch_status else (max(0, min(limit, 1000)),)
            rows = conn.execute(query, args).fetchall()
        return [_item(row) for row in rows]