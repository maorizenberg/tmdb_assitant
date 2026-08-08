from __future__ import annotations

import json
import os

import httpx

from tmdb_assistant.intents import ACTION_KEYS, Intent

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_ENV = "OPENROUTER_API_KEY"
OPENROUTER_MODEL_ENV = "OPENROUTER_MODEL"
DEFAULT_OPENROUTER_MODEL = "openai/gpt-oss-20b:free"

ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"
ANTHROPIC_MODEL_ENV = "ANTHROPIC_MODEL"
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-4-5"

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
    return bool(os.environ.get(OPENROUTER_KEY_ENV) or os.environ.get(ANTHROPIC_KEY_ENV))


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


def _parse_openrouter(question: str, genres: dict[str, int], model: str) -> dict:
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
        "max_tokens": 200,
    }
    resp = httpx.post(
        f"{OPENROUTER_BASE}/chat/completions",
        headers=headers,
        json=body,
        timeout=30.0,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    return _clean_json(content)


def _parse_anthropic(question: str, genres: dict[str, int], model: str) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    resp = client.messages.create(
        model=model,
        max_tokens=200,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": f"Recognized genres: {sorted(genres)}\nQuestion: {question}",
            }
        ],
    )
    text = "".join(b.text for b in resp.content if b.type == "text")
    return _clean_json(text)


def parse_question(question: str, genres: dict[str, int] | None = None) -> Intent | None:
    genres = genres or {}
    if os.environ.get(OPENROUTER_KEY_ENV):
        model = os.environ.get(OPENROUTER_MODEL_ENV, DEFAULT_OPENROUTER_MODEL)
        data = _parse_openrouter(question, genres, model)
    elif os.environ.get(ANTHROPIC_KEY_ENV):
        model = os.environ.get(ANTHROPIC_MODEL_ENV, DEFAULT_ANTHROPIC_MODEL)
        data = _parse_anthropic(question, genres, model)
    else:
        return None
    return _to_intent(data, question, genres)
