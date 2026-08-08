# tmdb-assistant

Ask questions about movies and TV shows in plain English. Get recommendations, details, ratings, release dates, directors, and trending/popular lists — powered by the [TMDB API](https://developers.themoviedb.org/3).

Built with Python + [uv](https://docs.astral.sh/uv/).

## Setup

```bash
uv sync

# get a free API key at https://www.themoviedb.org/settings/api
export TMDB_API_KEY=your_key_here
```

## Usage

Interactive REPL:

```bash
uv run tmdb-assistant
```

Single question (no REPL):

```bash
uv run tmdb-assistant "recommend me a thriller movie"
```

### Example questions

```
recommend me a thriller movie
recommend me something like Inception
recommend me a tv show
what is Inception about
who directed The Godfather
rating of The Dark Knight
when was Breaking Bad released
search for Blade Runner
what is trending
popular sci-fi movies
help
quit
```

### Supported intents

| Intent | Examples |
| --- | --- |
| Recommend by genre | `recommend me a comedy show`, `recommend a sci-fi movie` |
| Recommend similar | `recommend me something like Interstellar`, `movies similar to Alien` |
| Recommendation fallback | `recommend me something`, `recommend a movie` |
| Details / synopsis | `what is The Matrix about`, `tell me about Dune` |
| Rating | `rating of The Dark Knight`, `how is Oppenheimer rated` |
| Release date | `when was Breaking Bad released` |
| Director / creator | `who directed Pulp Fiction` |
| Search | `search for Blade Runner` |
| Trending / popular | `what is trending`, `popular sci-fi movies` |

## Structure

```
src/tmdb_assistant/
├── client.py    # thin TMDB v3 API wrapper (httpx)
├── intents.py   # natural-language intent + genre/media parsing
└── cli.py       # REPL + result rendering (rich)
```
