from __future__ import annotations

import re
from dataclasses import dataclass, field

MEDIA_TV_WORDS = ("tv show", "tv series", "tv", "series", "show")
MEDIA_MOVIE_WORDS = ("movie", "film")

ACTION_KEYWORDS = {
    "similar": ("similar to", "like "),
    "recommend": ("recommend", "suggest", "suggestion"),
    "search": ("search", "find", "look up", "lookup"),
    "trending": ("trending", "hot right now", "what is hot"),
    "upcoming": ("coming", "upcoming", "expected", "anticipated", "most excited", "release soon", "releasing", "in theaters soon", "new releases"),
    "popular": ("popular", "most popular"),
    "best": ("best", "top rated", "greatest", "must watch", "top "),
    "release_date": ("released", "release date", "when did", "when was", "came out"),
    "rating": ("rating", "score", "rated", "how good"),
    "director": ("directed", "director", "who made"),
    "info": (
        "tell me about",
        "what is",
        "what's",
        "about ",
        "info",
        "summarize",
        "summary",
    ),
}

ACTION_KEYS = tuple(ACTION_KEYWORDS.keys())

RECOMMEND_FALLBACK_WORDS = ("something", "anything", "something good")
RECOMMEND_LEADING_WORDS = ("me", "a", "an", "the", "to watch", "some")


@dataclass
class Intent:
    action: str
    media_type: str = "multi"
    query: str = ""
    genre: str | None = None
    year: int | None = None
    raw: str = ""


def _clean(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[?!.]+$", "", text).strip()
    return text


def _year_in(text: str) -> int | None:
    match = re.search(r"\b(20\d\d)\b", text)
    return int(match.group(1)) if match else None


def _media_type(text: str) -> str | None:
    for word in MEDIA_TV_WORDS:
        if word in text:
            return "tv"
    for word in MEDIA_MOVIE_WORDS:
        if word in text:
            return "movie"
    return None


def _genre_in(text: str, genres: dict[str, int]) -> str | None:
    for name in genres:
        if name in text:
            return name
    return None


def _strip_media_words(text: str) -> str:
    for word in MEDIA_TV_WORDS + MEDIA_MOVIE_WORDS:
        text = re.sub(rf"\b{re.escape(word)}\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _after_keyword(text: str, keywords: tuple[str, ...]) -> str | None:
    for kw in keywords:
        if kw in text:
            idx = text.find(kw)
            rest = text[idx + len(kw) :].strip()
            rest = rest.strip(": ")
            if rest:
                return rest
    return None


def _clean_title(text: str) -> str:
    for phrase in (
        "what is the rating of",
        "what is the score of",
        "the rating of",
        "the score of",
        "rating of",
        "how is",
        "what is the plot of",
        "what is the story of",
        "what is",
        "what's",
        "tell me about",
        "when was",
        "when did",
        "who directed",
        "who made",
        "release date",
        "released",
        "info on",
        "summarize",
        "summary of",
        "about",
    ):
        text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text)
    text = re.sub(r"\s+", " ", text)
    return _strip_media_words(text).strip(" ,:;")


def parse(question: str, genres: dict[str, int] | None = None) -> Intent:
    genres = genres or {}
    text = _clean(question)
    intent = Intent(action="unknown", media_type="multi", query=text, raw=question)

    media_type = _media_type(text)
    if media_type:
        intent.media_type = media_type

    intent.year = _year_in(text)

    for action, keywords in ACTION_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            intent.action = action
            rest = _after_keyword(text, keywords)
            if action in ("similar", "search", "info", "release_date", "rating", "director"):
                if action in ("info", "release_date", "rating", "director"):
                    intent.query = _clean_title(text)
                elif rest:
                    rest = rest.removeprefix("for ").strip()
                    intent.query = _strip_media_words(rest)
                else:
                    intent.query = _strip_media_words(text)
            elif action == "recommend":
                genre = _genre_in(text, genres)
                if genre:
                    intent.genre = genre
                    intent.query = ""
                elif rest:
                    for w in RECOMMEND_LEADING_WORDS:
                        rest = re.sub(rf"^{re.escape(w)} ", "", rest)
                    rest = _strip_media_words(rest).strip()
                    if rest and any(w in rest for w in RECOMMEND_FALLBACK_WORDS):
                        rest = ""
                    intent.query = rest or ""
            elif action in ("popular", "best"):
                genre = _genre_in(text, genres)
                if genre:
                    intent.genre = genre
            break

    return intent
