from __future__ import annotations

import os

import httpx

API_BASE = "https://api.themoviedb.org/3"
API_KEY_ENV = "TMDB_API_KEY"


class TMDBError(Exception):
    pass


class TMDBClient:
    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get(API_KEY_ENV)
        if not self.api_key:
            raise TMDBError(
                f"TMDB API key not set. Set the {API_KEY_ENV} environment variable "
                "or pass api_key. Get a key at https://www.themoviedb.org/settings/api"
            )
        self._client = httpx.Client(
            base_url=API_BASE, timeout=15.0, headers={"Accept": "application/json"}
        )
        self._movie_genres: dict[int, str] = {}
        self._tv_genres: dict[int, str] = {}
        self._runtime_cache: dict[tuple[str, int], int | None] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "TMDBClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _get(self, path: str, params: dict | None = None) -> dict:
        query = {"api_key": self.api_key}
        if params:
            query.update(params)
        resp = self._client.get(path, params=query)
        if resp.status_code == 401:
            raise TMDBError("Invalid TMDB API key.")
        if resp.status_code == 429:
            raise TMDBError("TMDB rate limit hit. Slow down or wait a minute.")
        resp.raise_for_status()
        return resp.json()

    def _items(self, path: str, params: dict | None = None) -> list[dict]:
        data = self._get(path, params)
        return data.get("results", [])

    def _load_genres(self, media_type: str) -> dict[int, str]:
        if media_type == "movie" and self._movie_genres:
            return self._movie_genres
        if media_type == "tv" and self._tv_genres:
            return self._tv_genres
        path = f"genre/{media_type}/list"
        mapping = {g["id"]: g["name"] for g in self._get(path).get("genres", [])}
        if media_type == "movie":
            self._movie_genres = mapping
        else:
            self._tv_genres = mapping
        return mapping

    def genre_names(self, media_type: str) -> dict[int, str]:
        return self._load_genres(media_type)

    def genre_name_for(self, media_type: str, genre_id: int) -> str | None:
        return self._load_genres(media_type).get(genre_id)

    def genre_id_for(self, media_type: str, name: str) -> int | None:
        lowered = name.lower()
        for gid, gname in self._load_genres(media_type).items():
            if gname.lower() == lowered or gname.lower() in lowered:
                return gid
        return None

    def search(self, query: str, media_type: str = "multi") -> list[dict]:
        path = "search/multi" if media_type == "multi" else f"search/{media_type}"
        return self._items(path, {"query": query, "page": 1})

    def details(self, media_type: str, item_id: int) -> dict:
        return self._get(f"{media_type}/{item_id}")

    def similar(self, media_type: str, item_id: int, limit: int = 10) -> list[dict]:
        return self._items(f"{media_type}/{item_id}/similar", {"page": 1})[:limit]

    def recommendations(
        self, media_type: str, item_id: int, limit: int = 10
    ) -> list[dict]:
        return self._items(f"{media_type}/{item_id}/recommendations", {"page": 1})[:limit]

    def trending(self, media_type: str = "all", limit: int = 10) -> list[dict]:
        return self._items(f"trending/{media_type}/week", {"page": 1})[:limit]

    def popular(self, media_type: str, limit: int = 10) -> list[dict]:
        return self._items(f"{media_type}/popular", {"page": 1})[:limit]

    def discover(
        self,
        media_type: str,
        genre_id: int | None = None,
        limit: int = 10,
        sort_by: str = "popularity.desc",
        min_vote_count: int | None = None,
        year: int | None = None,
        release_date_gte: str | None = None,
        release_date_lte: str | None = None,
    ) -> list[dict]:
        params: dict = {"sort_by": sort_by, "page": 1}
        if genre_id:
            params["with_genres"] = genre_id
        if min_vote_count:
            params["vote_count.gte"] = min_vote_count
        if year:
            key = "first_air_date_year" if media_type == "tv" else "primary_release_year"
            params[key] = year
        if release_date_gte:
            key = "first_air_date.gte" if media_type == "tv" else "primary_release_date.gte"
            params[key] = release_date_gte
        if release_date_lte:
            key = "first_air_date.lte" if media_type == "tv" else "primary_release_date.lte"
            params[key] = release_date_lte
        return self._items(f"discover/{media_type}", params)[:limit]

    def crew(self, media_type: str, item_id: int) -> list[dict]:
        return self._get(f"{media_type}/{item_id}/credits").get("crew", [])

    def external_ids(self, media_type: str, item_id: int) -> dict:
        return self._get(f"{media_type}/{item_id}/external_ids")

    def runtime(self, media_type: str, item_id: int) -> int | None:
        key = (media_type, item_id)
        if key not in self._runtime_cache:
            data = self._get(f"{media_type}/{item_id}")
            self._runtime_cache[key] = data.get("runtime")
        return self._runtime_cache[key]
