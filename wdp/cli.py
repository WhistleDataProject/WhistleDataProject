"""Whistle Data Project CLI (`wdp`).

Commands grow with the milestones (PLAN.md): archive (M0), claims (M2),
cluster (M3), extract/review/canon (M4), build (M5), daily (Actions).

``wdp archive`` (M0) fetches every configured source in ``rules/sources.yaml``
into the private archive, sharing one rate-limited :class:`Fetcher` (per-domain
politeness, SPEC §4) and one :class:`ArchiveStore` (idempotent raw writer, SPEC
§1). It is a no-op on a second run: the store returns ``written=False`` for
identical content, so re-archiving reports every source as skipped.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer
import yaml
from dotenv import load_dotenv

from wdp.archive.apifootball import ApiFootballFetcher
from wdp.archive.base import Fetcher
from wdp.archive.bbc import BbcFetcher
from wdp.archive.espn import EspnFetcher
from wdp.archive.fdorg import FdorgFetcher, match_id_for
from wdp.archive.fifa_web import FifaWebFetcher
from wdp.archive.guardian import GuardianFetcher
from wdp.archive.sources import load_sources
from wdp.archive.store import ArchiveStore
from wdp.archive.tsdb import TsdbFetcher
from wdp.archive.wikipedia import WikipediaFetcher

load_dotenv()

app = typer.Typer(help="Whistle Data Project pipeline", no_args_is_help=True)

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = REPO_ROOT / "rules" / "sources.yaml"
#: Committed spine location (SPEC §1). Overridable in tests.
SPINE_DIR = REPO_ROOT / "data" / "spine"


class _Skip(Exception):
    """Raised by a source handler when it cannot run (missing id / env)."""


class _RecordingArchiveStore(ArchiveStore):
    """ArchiveStore that records every ``save`` so the CLI can report per-source
    written/skipped outcomes (idempotency is surfaced from ``written``)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.writes: list[tuple[str, Path, bool]] = []

    def save(self, match_id, source_id, content, ext):
        path, written = super().save(match_id, source_id, content, ext)
        self.writes.append((source_id, path, written))
        return path, written


def _build_fetcher() -> Fetcher:
    """Shared rate-limited Fetcher (seam for offline tests)."""
    return Fetcher()


def _fd_id_from_match_id(match_id: str) -> int | None:
    if match_id.startswith("fd") and match_id[2:].isdigit():
        return int(match_id[2:])
    return None


def _load_spine(match_id: str) -> dict | None:
    path = SPINE_DIR / f"{match_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text())


# --- per-source handlers ------------------------------------------------------
# Each handler performs the source's GET(s) + archive, or raises _Skip(reason).
# fdorg/apifootball read their own env auth; a source whose identifier is not
# present in the spine ``source_ids`` block is skipped, never a crash.


def _h_fdorg(store, fetcher, match_id, ids, spine, sources_path):
    fd_id = (
        (spine or {}).get("fd_match_id")
        or ids.get("fd_match_id")
        or _fd_id_from_match_id(match_id)
    )
    if not fd_id:
        raise _Skip("no fd_match_id (match_id not fd{n} and none in spine)")
    try:
        f = FdorgFetcher(store=store, fetcher=fetcher)
    except ValueError as exc:
        raise _Skip(str(exc)) from exc
    f.fetch_match(fd_id)


def _h_apifootball(store, fetcher, match_id, ids, spine, sources_path):
    af = ids.get("af_fixture_id")
    if not af:
        raise _Skip("no af_fixture_id in spine source_ids")
    try:
        f = ApiFootballFetcher(store=store, fetcher=fetcher)
    except ValueError as exc:
        raise _Skip(str(exc)) from exc
    f.fetch_fixture(match_id, af)
    f.fetch_lineups(match_id, af)
    f.fetch_substitutions(match_id, af)


def _h_fifa_web(store, fetcher, match_id, ids, spine, sources_path):
    fifa_id = ids.get("fifa_match_id")
    if not fifa_id:
        raise _Skip("no fifa_match_id in spine source_ids")
    FifaWebFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, fifa_id
    )


def _h_bbc(store, fetcher, match_id, ids, spine, sources_path):
    live_id = ids.get("bbc_live_id")
    if not live_id:
        raise _Skip("no bbc_live_id in spine source_ids")
    BbcFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, live_id
    )


def _h_guardian(store, fetcher, match_id, ids, spine, sources_path):
    path_tail = ids.get("guardian_path")
    if not path_tail:
        raise _Skip("no guardian_path in spine source_ids")
    GuardianFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, path_tail
    )


def _h_espn(store, fetcher, match_id, ids, spine, sources_path):
    event_id = ids.get("espn_event_id")
    if not event_id:
        raise _Skip("no espn_event_id in spine source_ids")
    EspnFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, event_id
    )


def _h_wikipedia(store, fetcher, match_id, ids, spine, sources_path):
    title = ids.get("page_title")
    if not title:
        raise _Skip("no page_title in spine source_ids")
    WikipediaFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, title
    )


def _h_tsdb(store, fetcher, match_id, ids, spine, sources_path):
    event_id = ids.get("tsdb_event_id")
    if not event_id:
        raise _Skip("no tsdb_event_id in spine source_ids")
    TsdbFetcher(store=store, fetcher=fetcher, sources_path=sources_path).fetch(
        match_id, event_id
    )


_HANDLERS = {
    "fdorg": _h_fdorg,
    "apifootball": _h_apifootball,
    "fifa_web": _h_fifa_web,
    "bbc": _h_bbc,
    "guardian": _h_guardian,
    "espn": _h_espn,
    "wikipedia": _h_wikipedia,
    "tsdb": _h_tsdb,
}
#: Sources with no standalone handler and why they are skipped.
_COVERED = {"fifa_pdf": "discovered + archived via fifa_web"}


def _status_from_writes(new_writes: list[tuple[str, Path, bool]]) -> str:
    if not new_writes:
        return "ok (no payload)"
    written = sum(1 for _, _, w in new_writes if w)
    if written:
        return f"written ({written}/{len(new_writes)} new)"
    return "skipped (idempotent)"


def _archive_one_match(match_id, store, fetcher, sources_path=None):
    """Fetch every configured source for ``match_id``; echo a per-source summary.

    Returns the list of ``(source_id, status)`` rows (also printed).
    """
    spine = _load_spine(match_id)
    ids = (spine or {}).get("source_ids", {}) or {}
    rows: list[tuple[str, str]] = []
    typer.echo(f"archive match {match_id} (spine: {'found' if spine else 'none'})")
    for source_id in load_sources(sources_path):
        if source_id in _COVERED:
            status = f"skip: {_COVERED[source_id]}"
        elif source_id not in _HANDLERS:
            status = "skip: no handler"
        else:
            before = len(store.writes)
            try:
                _HANDLERS[source_id](store, fetcher, match_id, ids, spine, sources_path)
                status = _status_from_writes(store.writes[before:])
            except _Skip as exc:
                status = f"skip: {exc}"
            except Exception as exc:  # network/HTTP error: report, never crash the run
                status = f"error: {type(exc).__name__}: {exc}"
        rows.append((source_id, status))
        typer.echo(f"  {source_id:12} {status}")
    return rows


@app.command()
def sources() -> None:
    """List the source registry (rules/sources.yaml)."""
    registry = yaml.safe_load(SOURCES_FILE.read_text())
    for source in registry["sources"]:
        typer.echo(f"{source['id']:12} trust={source['base_trust']}  {source['name']}")


@app.command()
def archive(
    match: str = typer.Option(None, "--match", help="match_id, e.g. fd537388"),
    since: str = typer.Option(
        None, "--since", help="ISO date; all WC matches with utcDate >= this"
    ),
) -> None:
    """Fetch all configured sources into the private archive (idempotent)."""
    if bool(match) == bool(since):
        typer.echo("archive: pass exactly one of --match or --since", err=True)
        raise typer.Exit(code=2)

    store = _RecordingArchiveStore()
    fetcher = _build_fetcher()

    if match:
        _archive_one_match(match, store, fetcher)
        raise typer.Exit(code=0)

    # --since: build the match universe from fdorg WC fixtures, filter by date.
    try:
        fdorg = FdorgFetcher(store=store, fetcher=fetcher)
    except ValueError as exc:
        typer.echo(f"archive --since needs the fdorg spine token: {exc}", err=True)
        raise typer.Exit(code=2)

    fixtures = fdorg.list_competition_matches("WC")
    universe = [
        m
        for m in fixtures
        if (m.get("utcDate") or "") >= since and m.get("id") is not None
    ]
    typer.echo(f"archive --since {since}: {len(universe)}/{len(fixtures)} WC matches")
    for fixture in universe:
        _archive_one_match(match_id_for(fixture["id"]), store, fetcher)
    raise typer.Exit(code=0)


if __name__ == "__main__":
    app()
