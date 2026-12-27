"""Search public Bangumi subjects without returning spoiler-prone plot summaries."""

from urllib.parse import quote

import httpx


async def _subjects(arguments: dict, ctx: dict) -> list[dict] | str:
    keyword = str(arguments.get("keyword") or arguments.get("query") or arguments.get("title") or "").strip()
    if not keyword or keyword in {".", ".."}:
        return "请提供要在 Bangumi 检索的作品名。"
    user_agent = ctx.get("settings", {}).get("user_agent") or "CineCompanion/1.0 (Bangumi plugin)"
    url = f"https://api.bgm.tv/search/subject/{quote(keyword, safe='')}?responseGroup=small"
    try:
        async with httpx.AsyncClient(timeout=8.0, headers={"User-Agent": user_agent}) as client:
            response = await client.get(url)
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError):
        return "Bangumi 暂时无法访问，请稍后再试。"
    if not isinstance(data, dict) or data.get("error"):
        return "Bangumi 暂时无法完成搜索，请稍后再试。"
    return [item for item in (data.get("list") or [])[:5]
            if isinstance(item, dict) and str(item.get("id", "")).isdigit()]


async def search_media(arguments: dict, ctx: dict) -> list[dict]:
    if arguments.get("media_type") == "movie":
        return []
    items = await _subjects(arguments, ctx)
    if isinstance(items, str):
        return []
    rows = []
    for item in items:
        if item.get("type") not in (2, 6):  # Anime / live action only, not books or games.
            continue
        year = str(item.get("air_date") or "")[:4]
        rows.append({"id": item["id"], "media_type": "tv", "title": item.get("name_cn") or item.get("name"),
                     "year": int(year) if year.isdecimal() else None})
    return rows


async def search_bangumi(arguments: dict, ctx: dict) -> str:
    items = await _subjects(arguments, ctx)
    if isinstance(items, str):
        return items
    results = []
    for item in items:
        title = item.get("name_cn") or item.get("name")
        if title:
            date = f"（{item['air_date']}）" if item.get("air_date") else ""
            results.append(f"《{title}》{date} https://bgm.tv/subject/{item['id']}")
    return "\n".join(results) or "Bangumi 未找到匹配的条目，试试原名或更短的关键词。"
