from __future__ import annotations

import json
import os
from typing import Callable

import httpx

from tmdb_assistant.intents import ACTION_KEYS, Intent

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_ENV = "OPENROUTER_API_KEY"
OPENROUTER_MODEL_ENV = "OPENROUTER_MODEL"
DEFAULT_OPENROUTER_MODEL = "openai/gpt-oss-20b:free"

_ACTION_VALUES = tuple(ACTION_KEYS)

SYSTEM_PROMPT = f"""You classify movie/TV questions into a fixed action set and extract structured fields.
Reply with JSON only, no markdown. Schema:
{{
  "action": one of {_ACTION_VALUES},
  "media_type": "movie" | "tv" | "multi",
  "query": "search title or empty",
  "genre": "genre name or null"
}}

Rules:
- action "recommend": question asks for a recommendation. Set query to the title the user
  wants recommendations SIMILAR TO (e.g. "something like Inception" -> query "Inception").
  Set genre if a genre is named (e.g. "recommend a comedy" -> genre "comedy", query "").
  If no title and no genre (e.g. "recommend me something"), query "" and genre null.
- action "similar": same as recommend-with-title, synonym.
- action "best": "best", "top", "greatest" lists of all time.
- action "popular": popularity lists; genre if named (e.g. "popular sci-fi movies" -> genre "sci-fi").
- action "trending": what is trending/hot now.
- action "search": explicit find/search. query = search terms, WITHOUT leading "for".
- action "info": "what is X about", "tell me about X". query = the title.
- action "release_date": "when was X released". query = title.
- action "rating": "rating of X". query = title.
- action "director": "who directed X". query = title.
- action "unknown": cannot map to anything above.
- media_type: "movie" if movie words (movie/film), "tv" if show words (tv/show/series),
  else "multi" unless context is clear.
- genre: exact TMDB genre name when the user names one, else null.
- query: strip filler words ("the", "a", "me", "please"). Never include "movie"/"show"/"series" in query.
- Always pick exactly one action. Never invent actions."""


def available() -> bool:
    return bool(os.environ.get(OPENROUTER_KEY_ENV))


def _clean_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    if text.startswith("```json"):
        text = text[7:].strip().rstrip("`").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


def _to_intent(data: dict, question: str, genres: dict[str, int]) -> Intent:
    action = data.get("action", "unknown")
    if action not in _ACTION_VALUES:
        action = "unknown"
    genre = data.get("genre")
    if genre and genre.lower() not in genres:
        genre = None
    media_type = data.get("media_type", "multi")
    if media_type not in ("movie", "tv", "multi"):
        media_type = "multi"
    return Intent(
        action=action,
        media_type=media_type,
        query=(data.get("query") or "").strip(),
        genre=genre,
        raw=question,
    )


def _parse_openrouter(
    question: str,
    genres: dict[str, int],
    model: str,
    on_token: Callable[[str], None] | None = None,
) -> dict:
    headers = {
        "Authorization": f"Bearer {os.environ[OPENROUTER_KEY_ENV]}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Recognized genres: {sorted(genres)}\nQuestion: {question}",
            },
        ],
        "temperature": 0,
        "max_tokens": 1024,
        "stream": True,
    }
    content = ""
    with httpx.stream(
        "POST",
        f"{OPENROUTER_BASE}/chat/completions",
        headers=headers,
        json=body,
        timeout=60.0,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line or not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload.strip() == "[DONE]":
                break
            try:
                delta = json.loads(payload)["choices"][0]["delta"]
            except (json.JSONDecodeError, KeyError, IndexError):
                continue
            token = delta.get("content") or ""
            if not token:
                continue
            content += token
            if on_token:
                on_token(token)
    if not content.strip():
        raise ValueError("LLM returned empty response")
    return _clean_json(content)


def parse_question(
    question: str,
    genres: dict[str, int] | None = None,
    on_token: Callable[[str], None] | None = None,
) -> Intent | None:
    genres = genres or {}
    if os.environ.get(OPENROUTER_KEY_ENV):
        model = os.environ.get(OPENROUTER_MODEL_ENV, DEFAULT_OPENROUTER_MODEL)
        last: Exception | None = None
        for attempt in range(2):
            try:
                data = _parse_openrouter(
                    question, genres, model, on_token if attempt == 0 else None
                )
                break
            except Exception as exc:
                last = exc
                if attempt == 0:
                    continue
                raise last
    else:
        return None
    return _to_intent(data, question, genres)
