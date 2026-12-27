"""Strictly scoped metadata. Never forward a question to a search endpoint."""

import asyncio
import re
from contextlib import closing
from unicodedata import normalize

from .adapters import CineCatalogService, _consistent_key, _item
from .film_intent import classify_field, supports_direct
from .film_types import FilmDetails, FilmNote, FilmPoint, Work


def _match(work: Work, rows: list[dict]) -> dict:
    candidates = [row for row in rows if row.get("media_type") == work.media_type
                  and not (work.year and row.get("year") and row["year"] != work.year)]
    if work.tmdb_id:
        exact = [row for row in candidates if row.get("tmdb_id") == work.tmdb_id and _consistent_key(row)]
        if exact:
            return exact[0] if len(exact) == 1 else {}
    # Count all namesakes before deciding whether an ID-less result is unambiguous.
    matches = [row for row in candidates if work.year and row.get("year") == work.year
               and row.get("title") == work.title]
    if len(matches) != 1 or not _consistent_key(matches[0]):
        return {}
    if work.tmdb_id and matches[0].get("tmdb_id"):
        return {}  # Different known IDs cannot fall back to the same title.
    return matches[0]


def _cached(catalog, work):
    with closing(catalog.db.connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM media_items WHERE media_type=? AND (tmdb_id=? OR (title=? AND year=?)) "
            "ORDER BY tmdb_id=? DESC LIMIT 2",
            (work.media_type, work.tmdb_id, work.title, work.year, work.tmdb_id),
        )
        return _match(work, [_item(row) for row in rows])


def _facts(item: dict, field: str, platform: str | None) -> dict:
    if field == "year":
        return {"年份": item["year"]} if item.get("year") else {}
    if field == "rating":
        ratings = {k: v for k, v in (item.get("external_ratings") or {}).items()
                   if k in ("tmdb", "douban") and (not platform or k == platform)
                   and type(v) in (int, float) and 0 < v <= 10}
        return {"评分": ratings} if ratings else {}
    return {}


def _visible(data: dict, question: str, guard: bool) -> dict:
    if guard and "演员" in data:
        # Unseen character names must not enter model context with spoiler guard on.
        actors = []
        for actor in data["演员"]:
            role = actor.get("role") or ""
            actors.append({"name": actor["name"], "role": role if role in question else ""})
        return {**data, "演员": actors}
    return data


_TITLES = {"female_lead": "女主角", "male_lead": "男主角", "cast": "演员", "director": "导演",
           "writer": "编剧", "rating": "评分", "year": "年份", "role": "演员"}


def lookup_terms(field: str, terms: str) -> str:
    """Retrieve annotated fields by canonical topic even for a lexically unrelated alias."""
    return f"{_TITLES[field]} {terms}" if field in _TITLES else terms


def attributed(store, point: FilmPoint | None, field: str) -> list[FilmNote]:
    """Only short explicit fields from a curated record, never guessed plot extractions."""
    if not point or field not in ("female_lead", "male_lead", "director", "writer"):
        return []
    return store.field_notes(point, _TITLES[field])


def answer_for(facts: dict, field: str, question: str) -> tuple[str, str]:
    """Full answer or separately labelled partial evidence. Cast order is not a role."""
    if not facts or field not in _TITLES:
        return "", ""
    source, data = next(iter(facts.items()))
    if field == "year":
        year = data if isinstance(data, int) else data.get("年份")
        return (f"作品年份是 {year} 年（{source}）。" if year else ""), ""
    if field == "rating":
        scores = "、".join(f"{k} {v:g} 分" for k, v in data.get("评分", {}).items())
        return (f"{scores}（{source}）。" if scores else ""), ""
    if field in ("director", "writer"):
        names = "、".join(dict.fromkeys(data.get(_TITLES[field], [])))
        return (f"{_TITLES[field]}是{names}（{source}）。" if names else ""), ""
    cast = data.get("演员", [])
    if field == "role":
        pairs = {(c["name"], c["role"]) for c in cast if len(c.get("role") or "") >= 2 and c["role"] in question}
        if len(pairs) == 1:
            actor, role = pairs.pop()
            if supports_direct(question.replace(role, "", 1), field):
                return f"{role}由{actor}饰演（{source}）。", ""
        return "", ""
    names = "、".join(dict.fromkeys(c["name"] for c in cast[:6]))
    if not names:
        return "", ""
    if field == "cast":
        return f"演员有{names}等（{source}）。", ""
    labelled = {c["name"] for c in cast if c.get("role") == _TITLES[field]}
    if len(labelled) == 1:
        return f"{_TITLES[field]}是{labelled.pop()}（{source}）。", ""
    return "", f"{source}列出的演员有{names}等，未标明谁是{_TITLES[field]}。"


def _player(details: FilmDetails, field: str) -> dict:
    if field == "rating" and details.rating:
        return {"评分": {"tmdb": details.rating}}
    if field == "year" and details.year:
        return {"年份": details.year}
    if field == "director" and details.directors:
        return {"导演": details.directors}
    if field == "writer" and details.writers:
        return {"编剧": details.writers}
    if field in ("role", "cast", "female_lead", "male_lead") and details.cast:
        return {"演员": [member.model_dump() for member in details.cast]}
    return {}


async def metadata(catalog: CineCatalogService, point: FilmPoint | None, question: str, *,
                   field: str | None = None, details: FilmDetails | None = None, guard: bool = False) -> dict:
    """No plugins or default unconfigured Douban. Only title, type or numeric work id."""
    if not point:
        return {}
    field = field or classify_field(question)
    if field not in _TITLES:
        return {}
    work = point.work
    if field == "year" and work.year:
        return {"作品年份": work.year}
    platform = None
    if field == "rating":
        # Provider identity constrains the result; it never selects the question field.
        text = normalize("NFKC", question).casefold()
        requested = {key for key in ("douban", "tmdb") if key in text}
        if "豆瓣" in text:
            requested.add("douban")
        if len(requested) > 1:
            return {}
        platform = next(iter(requested), None)
    if details and (work.media_type, work.tmdb_id) == (details.media_type, details.tmdb_id) and (
        not work.year or not details.year or work.year == details.year
    ):
        if platform != "douban" and (found := _player(details, field)):
            return {"播放器资料": _visible(found, question, guard)}
    if field not in ("rating", "year"):
        field = "credits"
    cached = _cached(catalog, work)
    if found := _facts(cached, field, platform):
        return {"本地片库": found}
    title_safe = re.fullmatch(r"[\w ·:：，。！？、()（）《》.’-]{1,80}", work.title)
    tmdb_id = work.tmdb_id or cached.get("tmdb_id")
    for name in ("tmdb", "douban"):
        if platform and name != platform:
            continue
        adapter = getattr(catalog, name, None)
        if not adapter or (field == "credits" and name != "tmdb"):
            continue
        cfg = adapter.router.get_configured_slot(name)
        if not cfg or cfg.options.get("enabled") is False or (name == "tmdb" and not cfg.api_key):
            continue
        try:
            async with asyncio.timeout(0.65):
                if field != "credits" or not tmdb_id:
                    if not title_safe:
                        continue
                    rows = await adapter.search(work.title, work.media_type)
                    match = _match(work, rows)
                    if facts := _facts(match, field, platform):
                        return {name: facts}
                    tmdb_id = match.get("tmdb_id")
                if field == "credits" and type(tmdb_id) is int and tmdb_id > 0:
                    if credits := await adapter.credits(work.media_type, tmdb_id, cfg):
                        return {"TMDB 演职员": _visible(credits, question, guard)}
        except (ValueError, TypeError, TimeoutError):
            continue
    return {}
