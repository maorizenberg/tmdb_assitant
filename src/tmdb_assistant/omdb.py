from __future__ import annotations

import os
import re
from typing import Callable

import httpx

OMDB_KEY_ENV = "OMDB_API_KEY"
OMDB_BASE = "https://www.omdbapi.com"

IMDB_CACHE: dict[int, tuple[str, str] | None] = {}


def available() -> bool:
    return bool(os.environ.get(OMDB_KEY_ENV))


def _format_votes(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return "?"
    n = int(digits)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _fetch(imdb_id: str, media_type: str) -> tuple[str, str] | None:
    params = {"apikey": os.environ[OMDB_KEY_ENV], "i": imdb_id}
    if media_type == "tv":
        params["type"] = "series"
    elif media_type == "movie":
        params["type"] = "movie"
    resp = httpx.get(OMDB_BASE, params=params, timeout=10.0)
    resp.raise_for_status()
    data = resp.json()
    if data.get("Response") != "True":
        return None
    rating = data.get("imdbRating") or ""
    votes = data.get("imdbVotes") or ""
    if rating == "N/A":
        rating = ""
    if votes == "N/A":
        votes = ""
    if not rating and not votes:
        return None
    return rating, _format_votes(votes)


def imdb_rating(
    tmdb_item_id: int,
    media_type: str,
    resolve_imdb_id: Callable[[str, int], str | None],
) -> tuple[str, str] | None:
    if not available():
        return None
    if tmdb_item_id in IMDB_CACHE:
        return IMDB_CACHE[tmdb_item_id]
    ttype = media_type if media_type in ("movie", "tv") else "movie"
    try:
        imdb_id = resolve_imdb_id(ttype, tmdb_item_id)
        result = _fetch(imdb_id, ttype) if imdb_id else None
    except Exception:
        result = None
    IMDB_CACHE[tmdb_item_id] = result
    return result
