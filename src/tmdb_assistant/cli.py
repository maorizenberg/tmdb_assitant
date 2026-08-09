from __future__ import annotations

import importlib
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from tmdb_assistant import buzz, llm, omdb
from tmdb_assistant.client import TMDBClient, TMDBError
from tmdb_assistant.intents import parse

console = Console()

LAST_LIST: dict = {}

HELP_TEXT = """
Ask questions about movies and TV shows. Examples:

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
  help / quit
"""


def _title(item: dict) -> str:
    return item.get("title") or item.get("name") or item.get("original_name") or "?"


def _date(item: dict) -> str:
    return item.get("release_date") or item.get("first_air_date") or "?"


def _year(item: dict) -> str:
    return _date(item)[:4]


def _month_year(item: dict) -> str:
    raw = _date(item)
    try:
        return datetime.fromisoformat(raw).strftime("%b %Y")
    except ValueError:
        return raw[:7] or "?"
def _genres_str(client: TMDBClient, item: dict) -> str:
    media_type = item.get("media_type", "movie")
    ids = item.get("genre_ids") or []
    if ids:
        names = [
            client.genre_name_for(media_type, gid)
            for gid in ids
            if client.genre_name_for(media_type, gid)
        ]
        return ", ".join(names)
    names = [
        g.get("name")
        for g in item.get("genres", [])
        if g.get("name")
    ]
    return ", ".join(names) or "?"


def _overview(item: dict) -> str:
    text = (item.get("overview") or "").strip()
    if not text:
        return "(no overview)"
    return text[:240] + ("..." if len(text) > 240 else "")


def _imdb_lookup(client: TMDBClient, item: dict) -> tuple[str, str] | None:
    ttype = item.get("media_type")
    if not ttype or ttype not in ("movie", "tv"):
        ttype = "movie"

    def resolve(t: str, i: int) -> str | None:
        return client.external_ids(t, i).get("imdb_id")

    return omdb.imdb_rating(item["id"], ttype, resolve)


def print_list(
    client: TMDBClient,
    items: list[dict],
    label: str,
    release_col: bool = False,
    trailer_views: dict[int, int | None] | None = None,
    min_runtime: int | None = None,
) -> None:
    LAST_LIST.update(items=list(items), label=label)
    if not items:
        console.print("[yellow]No results.[/yellow]")
        return
    if min_runtime:
        with console.status("Filtering by runtime…"):
            with ThreadPoolExecutor(max_workers=8) as pool:
                def run_of(item: dict) -> int | None:
                    ttype = item.get("media_type")
                    if ttype == "tv":
                        return None
                    return client.runtime("movie", item["id"])

                runtimes = list(pool.map(run_of, items))
        items = [it for it, r in zip(items, runtimes) if r is None or r >= min_runtime]
        if not items:
            console.print(f"[yellow]No {label.lower()} with runtime >= {min_runtime} min.[/yellow]")
            return
    show_imdb = omdb.available()
    imdb_lookup: dict[int, tuple[str, str] | None] = {}
    if show_imdb:
        with console.status("Fetching IMDb ratings…"):
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(_imdb_lookup, client, item): item["id"] for item in items}
                for fut in futures:
                    imdb_lookup[futures[fut]] = fut.result()
    show_trailer = trailer_views is not None
    table = Table(title=label, show_lines=True)
    table.add_column("Rank", justify="right", style="cyan")
    table.add_column("Title", style="bold")
    if release_col:
        table.add_column("Release")
    else:
        table.add_column("Year")
    table.add_column("TMDB")
    if show_imdb:
        table.add_column("IMDb", justify="center")
    if show_trailer:
        table.add_column("Trailer views", justify="right")
    table.add_column("Genre")
    for i, item in enumerate(items, 1):
        rating = item.get("vote_average") or 0
        row = [
            str(i),
            _title(item),
            _month_year(item) if release_col else _year(item),
            f"{rating:.1f}",
            _genres_str(client, item),
        ]
        if show_imdb:
            imdb = imdb_lookup.get(item["id"])
            cell = "-"
            if imdb:
                rating_str, votes = imdb
                cell = f"{rating_str} / {votes}" if rating_str else votes
            row.insert(4, cell)
        if show_trailer:
            v = trailer_views.get(item["id"])
            row.insert(5, f"{v:,}" if v else "-")
        table.add_row(*row)
    console.print(table)


def print_details(client: TMDBClient, item: dict, kind: str) -> None:
    title = _title(item)
    console.print(
        Panel.fit(
            f"[bold]{title}[/bold] ({_year(item)})  -  "
            f"[cyan]{_genres_str(client, item)}[/cyan]\n\n"
            f"{_overview(item)}\n\n"
            f"Rating: [bold yellow]{item.get('vote_average', 0):.1f}/10[/bold yellow]  "
            f"Votes: {item.get('vote_count', 0)}",
            title=kind.capitalize(),
        )
    )


def _first(client: TMDBClient, query: str, media_type: str) -> dict | None:
    results = client.search(query, media_type)
    if media_type == "multi":
        results = [r for r in results if r.get("media_type") in ("movie", "tv")]
    return results[0] if results else None


def handle(client: TMDBClient, intent) -> None:
    action = intent.action
    media = intent.media_type
    query = intent.query

    if action == "help":
        console.print(HELP_TEXT)
        return

    if action == "similar":
        target = _first(client, query, media)
        if not target:
            console.print(f"[yellow]No match for '{query}'.[/yellow]")
            return
        ttype = target.get("media_type", media if media != "multi" else "movie")
        console.print(f"[cyan]'{_title(target)}' ({_year(target)})[/cyan]")
        recs = client.recommendations(ttype, target["id"])
        sims = client.similar(ttype, target["id"])
        seen = {r["id"] for r in recs}
        merged = recs + [s for s in sims if s["id"] not in seen]
        print_list(client, merged[:10], "Because you liked it:")
        return

    if action == "recommend":
        if intent.genre:
            m = media if media != "multi" else "movie"
            gid = client.genre_id_for(m, intent.genre)
            if not gid:
                console.print(f"[yellow]Unknown {m} genre '{intent.genre}'.[/yellow]")
                return
            if not query:
                items = client.discover(m, genre_id=gid)
                print_list(client, items, f"Top {m}s: {intent.genre.capitalize()}")
                return
            target = _first(client, query, media)
            if not target:
                console.print(f"[yellow]No match for '{query}'.[/yellow]")
                return
            ttype = target.get("media_type", m)
            recs = client.recommendations(ttype, target["id"])
            sims = client.similar(ttype, target["id"])
            seen = {r["id"] for r in recs}
            merged = recs + [s for s in sims if s["id"] not in seen]
            filtered = [r for r in merged if gid in (r.get("genre_ids") or [])]
            console.print(
                f"[cyan]'{_title(target)}' meets {intent.genre.capitalize()}[/cyan]"
            )
            print_list(client, filtered[:10], f"{intent.genre.capitalize()} picks like it")
            return
        elif query:
            target = _first(client, query, media)
            if not target:
                console.print(f"[yellow]No match for '{query}'.[/yellow]")
                return
            ttype = target.get("media_type", media if media != "multi" else "movie")
            console.print(f"[cyan]Since you like '{_title(target)}' ({_year(target)})[/cyan]")
            recs = client.recommendations(ttype, target["id"])
            sims = client.similar(ttype, target["id"])
            seen = {r["id"] for r in recs}
            merged = recs + [s for s in sims if s["id"] not in seen]
            print_list(client, merged[:10], "Recommendations:")
        else:
            if media == "tv":
                items = client.popular("tv")
                print_list(client, items, "Popular TV shows right now")
            elif media == "movie":
                items = client.popular("movie")
                print_list(client, items, "Popular movies right now")
            else:
                items = client.trending("all")
                print_list(client, items, "Trending this week")
        return

    if action == "search":
        results = client.search(query, media)
        if media == "multi":
            results = [r for r in results if r.get("media_type") in ("movie", "tv")]
        print_list(client, results[:10], f"Results for '{query}'")
        return

    if action == "best":
        m = media if media != "multi" else "movie"
        items = client.discover(
            m,
            genre_id=client.genre_id_for(m, intent.genre) if intent.genre else None,
            sort_by="vote_average.desc",
            min_vote_count=100 if intent.year else 10000,
            year=intent.year,
        )
        if intent.year:
            label = f"Best {m}s of {intent.year}"
        elif intent.genre:
            label = f"Best {m}s: {intent.genre.capitalize()}"
        else:
            label = f"Best {m}s of all time"
        print_list(
            client,
            items,
            label,
            min_runtime=60 if m == "movie" else None,
        )
        return

    if action == "upcoming":
        m = media if media != "multi" else "movie"
        today = date.today().isoformat()
        lte = f"{intent.year}-12-31" if intent.year else None
        anticipated = any(w in intent.raw.lower() for w in ("expected", "anticipated", "most excited"))
        items = client.discover(
            m,
            genre_id=client.genre_id_for(m, intent.genre) if intent.genre else None,
            sort_by="popularity.desc",
            limit=50,
            release_date_gte=today,
            release_date_lte=lte,
        )
        if items:
            with console.status("Filtering placeholder titles…"):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    def has_imdb_id(item: dict) -> bool:
                        try:
                            return bool(client.external_ids(m, item["id"]).get("imdb_id"))
                        except Exception:
                            return False
                    keep = list(pool.map(has_imdb_id, items))
            dropped = keep.count(False)
            items = [it for it, k in zip(items, keep) if k]
            if dropped:
                console.print(f"[dim]Filtered {dropped} placeholder title(s) (no IMDb id).[/dim]")
        if items:
            with console.status("Filtering placeholder titles…"):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    def has_imdb_id(item: dict) -> bool:
                        try:
                            return bool(client.external_ids(m, item["id"]).get("imdb_id"))
                        except Exception:
                            return False
                    keep = list(pool.map(has_imdb_id, items))
            dropped = keep.count(False)
            items = [it for it, k in zip(items, keep) if k]
            if dropped:
                console.print(f"[dim]Filtered {dropped} placeholder title(s) (no IMDb id).[/dim]")
        trailer_views = None
        if anticipated and items:
            with console.status("Scoring anticipation…"):
                scores, views = buzz.composite(items)
            ordered = sorted(
                zip(items, scores, views),
                key=lambda t: (t[1], -t[0].get("popularity") or 0),
            )
            items = [t[0] for t in ordered]
            trailer_views = {t[0]["id"]: t[2] for t in ordered}
        else:
            items = sorted(
                items,
                key=lambda it: it.get("release_date") or it.get("first_air_date") or "",
            )
        items = items[:10]
        label = f"Coming in {intent.year}" if intent.year else "Coming soon"
        if anticipated:
            label = f"Most expected in {intent.year}" if intent.year else "Most expected"
        if intent.genre:
            label += f": {intent.genre.capitalize()}"
        print_list(
            client,
            items,
            label,
            release_col=True,
            trailer_views=trailer_views,
            min_runtime=60 if m == "movie" else None,
        )
        return

    if action == "trending":
        m = "all" if media == "multi" else media
        print_list(client, client.trending(m), "Trending this week")
        return

    if action == "popular":
        m = media if media != "multi" else "movie"
        if intent.genre:
            gid = client.genre_id_for(m, intent.genre)
            if not gid:
                console.print(f"[yellow]Unknown {m} genre '{intent.genre}'.[/yellow]")
                return
            items = client.discover(m, genre_id=gid)
            print_list(
                client,
                items,
                f"Popular {m}s: {intent.genre.capitalize()}",
                min_runtime=60 if m == "movie" else None,
            )
            return
        print_list(
            client,
            client.popular(m),
            f"Popular {m}s",
            min_runtime=60 if m == "movie" else None,
        )
        return

    if action == "info":
        target = _first(client, query, media)
        if not target:
            console.print(f"[yellow]No match for '{query}'.[/yellow]")
            return
        ttype = target.get("media_type", media if media != "multi" else "movie")
        print_details(client, client.details(ttype, target["id"]), ttype)
        return

    if action == "release_date":
        target = _first(client, query, media)
        if not target:
            console.print(f"[yellow]No match for '{query}'.[/yellow]")
            return
        console.print(f"[bold]{_title(target)}[/bold] came out [cyan]{_date(target)}[/cyan]")
        return

    if action == "rating":
        target = _first(client, query, media)
        if not target:
            console.print(f"[yellow]No match for '{query}'.[/yellow]")
            return
        score = target.get("vote_average") or 0
        console.print(
            f"[bold]{_title(target)}[/bold] rating: [bold yellow]{score:.1f}/10[/bold yellow] "
            f"({target.get('vote_count', 0)} votes)"
        )
        return

    if action == "director":
        target = _first(client, query, media)
        if not target:
            console.print(f"[yellow]No match for '{query}'.[/yellow]")
            return
        ttype = target.get("media_type", media if media != "multi" else "movie")
        if ttype == "tv":
            creators = (target.get("created_by") or [{}])
            names = [c.get("name") for c in creators if c.get("name")]
            console.print(
                f"[bold]{_title(target)}[/bold] created by {', '.join(names) or 'unknown'}"
            )
            return
        crew = client.crew(ttype, target["id"])
        directors = [c["name"] for c in crew if c.get("job") == "Director"]
        if not directors:
            console.print(f"[yellow]No director found for '{_title(target)}'.[/yellow]")
            return
        console.print(f"[bold]{_title(target)}[/bold] directed by {', '.join(directors)}")
        return

    raw = intent.raw.lower()
    if LAST_LIST and any(w in raw for w in ("vote", "rank", "their", "them", "list")):
        print_list(client, LAST_LIST["items"], LAST_LIST["label"])
        return
    console.print("[yellow]Not sure what you mean. Try:[/yellow]")
    console.print(HELP_TEXT)


_llm_failures = 0
_llm_disabled = False

_PKG_DIR = Path(__file__).parent


def _scan_mtimes() -> dict[str, float]:
    return {str(p): p.stat().st_mtime for p in _PKG_DIR.glob("*.py")}


def _maybe_reload(client: TMDBClient, baseline: dict[str, float]):
    changed = [
        p for p, m in _scan_mtimes().items()
        if baseline.get(p) != m
    ]
    if not changed:
        return client, baseline, False
    for name in ("client", "intents", "omdb", "llm", "cli"):
        importlib.reload(sys.modules[f"tmdb_assistant.{name}"])
    cli_mod = sys.modules[__name__]
    client.close()
    new_client = cli_mod.TMDBClient()
    console.print(
        f"[dim]Reloaded {len(changed)} changed file(s); session caches reset.[/dim]"
    )
    return new_client, cli_mod._scan_mtimes(), True


def _handle_question(client: TMDBClient, question: str, all_genres: dict[str, int]) -> None:
    global _llm_failures, _llm_disabled
    intent = None
    if llm.available() and not _llm_disabled:
        with console.status("Parsing question…"):
            try:
                intent = llm.parse_question(question, all_genres)
                _llm_failures = 0
            except Exception as exc:
                _llm_failures += 1
                msg = str(exc)
                hint = ""
                if "429" in msg or "rate" in msg.lower() or "quota" in msg.lower():
                    hint = " Free-tier budget or rate limit likely hit."
                if _llm_failures >= 2:
                    _llm_disabled = True
                    hint += " LLM disabled for this session; using keyword parser."
                console.print(
                    f"[bold yellow]Warning: LLM parsing failed ({escape(msg)}); "
                    f"using basic keyword parser.{hint}[/bold yellow]"
                )
        if intent and intent.action != "unknown":
            desc = escape(intent.query or intent.genre or "general")
            console.print(
                f"[bold cyan]→ {intent.action}[/bold cyan] "
                f"({intent.media_type}, '{desc}')"
            )
    if intent is None:
        intent = parse(question, all_genres)
    try:
        handle(client, intent)
    except TMDBError as exc:
        console.print(f"[red]{exc}[/red]")
    except httpx.HTTPError as exc:
        console.print(f"[red]Network error: {exc}[/red]")


def main(argv: list[str] | None = None) -> int:
    args = argv or sys.argv[1:]
    load_dotenv(Path.cwd() / ".env")
    try:
        client = TMDBClient()
    except TMDBError as exc:
        console.print(f"[red]{exc}[/red]")
        return 1

    with client:
        all_genres: dict[str, int] = {}
        for m in ("movie", "tv"):
            for gid, name in client.genre_names(m).items():
                all_genres.setdefault(name.lower(), gid)

        if args:
            question = " ".join(args)
            _handle_question(client, question, all_genres)
            return 0

        console.print(Panel.fit("TMDB Assistant", subtitle="type 'help' for examples, 'quit' to exit"))
        baseline = _scan_mtimes()
        while True:
            client, baseline, reloaded = _maybe_reload(client, baseline)
            cli_mod = sys.modules[__name__]
            try:
                question = console.input("[bold green]> [/bold green]").strip()
            except (EOFError, KeyboardInterrupt):
                console.print()
                break
            if not question:
                continue
            if question.lower() in ("quit", "exit", "q"):
                break
            if question.lower() in ("help", "h", "?"):
                console.print(cli_mod.HELP_TEXT)
                continue
            cli_mod._handle_question(client, question, all_genres)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
