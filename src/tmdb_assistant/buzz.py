from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any

import httpx

YOUTUBE_KEY_ENV = "YOUTUBE_API_KEY"
YOUTUBE_SEARCH = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEOS = "https://www.googleapis.com/youtube/v3/videos"

_TRAILER_CACHE: dict[str, int | None] = {}


def available() -> bool:
    return bool(os.environ.get(YOUTUBE_KEY_ENV))


def _title(item: dict) -> str:
    return item.get("title") or item.get("name") or item.get("original_name") or "?"


def _year(item: dict) -> str:
    raw = item.get("release_date") or item.get("first_air_date") or ""
    return raw[:4]


def _trailer_views(title: str, year: str) -> int | None:
    key = f"{title}|{year}"
    if key in _TRAILER_CACHE:
        return _TRAILER_CACHE[key]
    views = None
    try:
        search = httpx.get(
            YOUTUBE_SEARCH,
            params={
                "part": "snippet",
                "type": "video",
                "q": f"{title} ({year}) official trailer",
                "key": os.environ[YOUTUBE_KEY_ENV],
                "maxResults": 1,
            },
            timeout=10.0,
        )
        search.raise_for_status()
        first = (search.json().get("items") or [{}])[0]
        video_id = (first.get("id") or {}).get("videoId")
        if video_id:
            videos = httpx.get(
                YOUTUBE_VIDEOS,
                params={
                    "part": "statistics",
                    "id": video_id,
                    "key": os.environ[YOUTUBE_KEY_ENV],
                },
                timeout=10.0,
            )
            videos.raise_for_status()
            stats = (videos.json().get("items") or [{}])[0].get("statistics") or {}
            views = int(stats.get("viewCount") or 0) or None
    except Exception:
        views = None
    _TRAILER_CACHE[key] = views
    return views


def _release_proximity(item: dict, today: date) -> float:
    raw = item.get("release_date") or item.get("first_air_date")
    if not raw:
        return 0.0
    try:
        days = max((date.fromisoformat(raw) - today).days, 0)
        return 1.0 / (days + 7)
    except ValueError:
        return 0.0


def _percentile_ranks(values: list[float]) -> dict[float, float]:
    ranked = sorted(values, reverse=True)
    n = len(ranked)
    return {v: (ranked.index(v) + 1) / n for v in values}


def composite(items: list[dict], use_youtube: bool = True) -> tuple[list[float], list[int | None]]:
    today = date.today()
    if available() and use_youtube:
        pairs = [(_title(item), _year(item)) for item in items]
        with ThreadPoolExecutor(max_workers=8) as pool:
            views: list[int | None] = list(pool.map(lambda p: _trailer_views(*p), pairs))
    else:
        views = [None] * len(items)

    pop_vals = [float(item.get("popularity") or 0.0) for item in items]
    prox_vals = [_release_proximity(item, today) for item in items]
    yt_vals = [float(v) for v in views if v is not None]

    pop_ranks = _percentile_ranks(pop_vals)
    prox_ranks = _percentile_ranks(prox_vals)
    yt_ranks = _percentile_ranks(yt_vals) if yt_vals else {}

    pop_w, prox_w, yt_w = 0.4, 0.0, 0.6
    scores: list[float] = []
    for i in range(len(items)):
        parts = [
            (pop_w, pop_ranks[pop_vals[i]]),
            (prox_w, prox_ranks[prox_vals[i]]),
        ]
        if views[i] is not None and yt_ranks:
            parts.append((yt_w, yt_ranks[float(views[i])]))
        weight_sum = sum(w for w, _ in parts)
        scores.append(sum(w * r for w, r in parts) / weight_sum)
    return scores, views
