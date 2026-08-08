from __future__ import annotations

import json
import os
import re
from typing import Callable

import httpx

from tmdb_assistant.intents import ACTION_KEYS, Intent

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_ENV = "OPENROUTER_API_KEY"
OPENROUTER_MODEL_ENV = "OPENROUTER_MODEL"
DEFAULT_OPENROUTER_MODEL = "openai/gpt-oss-20b:free"

_ACTION_VALUES = tuple(ACTION_KEYS)

TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "classify_question",
        "description": "Classify a movie/TV question into an action and extract structured fields.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(_ACTION_VALUES),
                    "description": (
                        "best: best/top/greatest lists (set year if named, e.g. 'best movies of 2026'). "
                        "upcoming: coming/upcoming/releasing/release soon (set year, e.g. 'coming in 2026'). "
                        "recommend: asks for recommendation; query=title to match, genre if named. "
                        "similar: 'like X' / similar to X; query=title. "
                        "search: explicit find/search; query=terms. "
                        "trending: trending/hot now. "
                        "popular: popularity lists; genre if named. "
                        "info: what is X about; query=title. "
                        "release_date: when was X released; query=title. "
                        "rating: rating of X; query=title. "
                        "director: who directed X; query=title. "
                        "unknown: cannot map."
                    ),
                },
                "media_type": {
                    "type": "string",
                    "enum": ["movie", "tv", "multi"],
                    "description": "movie if movie/film words, tv if tv/show/series words, else multi.",
                },
                "query": {
                    "type": "string",
                    "description": (
                        "Title or search terms. Empty string when none. "
                        "Strip filler (the, a, me, please). Never include movie/show/series words."
                    ),
                },
                "genre": {
                    "type": "string",
                    "description": "Exact TMDB genre name when the user names one, else empty string.",
                },
                "year": {
                    "type": "integer",
                    "description": "Calendar year if mentioned (e.g. 2026), else omit.",
                },
            },
            "required": ["action"],
        },
    },
}

SYSTEM_PROMPT = """Classify movie/TV questions using the classify_question tool.
- If the question says "coming"/"upcoming"/"releasing"/"release soon"/"coming out" (even combined
  with "best", e.g. "best movies coming in 2026"), use action "upcoming" with the year.
- Otherwise "best"/"top"/"greatest" -> action "best"; set year when a year is named.
- query must be a title, never "the movie"/"the show" phrasing.
- "recommend" with no title and no genre (e.g. "recommend me something") -> query empty, genre empty.
- genre must be an exact TMDB genre name.
- Always call the tool; never answer in prose."""


def available() -> bool:
    return bool(os.environ.get(OPENROUTER_KEY_ENV))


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
    year = data.get("year")
    if not isinstance(year, int) or not re.search(r"\b(19|20)\d\d\b", question):
        year = None
    return Intent(
        action=action,
        media_type=media_type,
        query=(data.get("query") or "").strip(),
        genre=genre,
        year=year,
        raw=question,
    )


def _aggregate_tool_arguments(
    lines: httpx.Response,
    on_token: Callable[[str], None] | None,
) -> tuple[str, str]:
    pieces: dict[int, str] = {}
    content = ""
    for line in lines.iter_lines():
        if not line or not line.startswith("data: "):
            continue
        payload = line[6:]
        if payload.strip() == "[DONE]":
            break
        try:
            delta = json.loads(payload)["choices"][0]["delta"]
        except (json.JSONDecodeError, KeyError, IndexError):
            continue
        text = delta.get("content")
        if text:
            content += text
        for tool_call in delta.get("tool_calls") or []:
            idx = tool_call.get("index", 0)
            args = (tool_call.get("function") or {}).get("arguments") or ""
            if args:
                pieces[idx] = pieces.get(idx, "") + args
                if on_token:
                    on_token(args)
    return pieces.get(0, ""), content


def _clean_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    return json.loads(text)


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
        "tools": [TOOL_SCHEMA],
        "tool_choice": "auto",
    }
    with httpx.stream(
        "POST",
        f"{OPENROUTER_BASE}/chat/completions",
        headers=headers,
        json=body,
        timeout=60.0,
    ) as resp:
        resp.raise_for_status()
        arguments, content = _aggregate_tool_arguments(resp, on_token)
    if arguments.strip():
        return json.loads(arguments)
    if content.strip():
        return _clean_json(content)
    raise ValueError("LLM returned no tool call and no content")


def parse_question(
    question: str,
    genres: dict[str, int] | None = None,
    on_token: Callable[[str], None] | None = None,
) -> Intent | None:
    genres = genres or {}
    if os.environ.get(OPENROUTER_KEY_ENV):
        model = os.environ.get(OPENROUTER_MODEL_ENV, DEFAULT_OPENROUTER_MODEL)
        last: Exception | None = None
        for attempt in range(3):
            try:
                data = _parse_openrouter(
                    question, genres, model, on_token if attempt == 0 else None
                )
                break
            except Exception as exc:
                last = exc
                if attempt < 2:
                    continue
                raise last
    else:
        return None
    return _to_intent(data, question, genres)
