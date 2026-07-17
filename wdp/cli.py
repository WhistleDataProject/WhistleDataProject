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
import os
import shutil
import tempfile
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
DRAW_RULES_FILE = REPO_ROOT / "rules" / "draw-2026.yaml"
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
#: Non-spine sources: everything archived per-match except the fdorg spine writer.
#: ``daily`` refreshes the fdorg spine separately (it writes committed data/spine),
#: then archives these into the private raw archive.
_NON_SPINE_SOURCES = (set(_HANDLERS) | set(_COVERED)) - {"fdorg"}
#: fdorg statuses that mean a match has been (or is being) played (SPEC §8 daily
#: universe / backfill). Excludes SCHEDULED/TIMED/POSTPONED/CANCELLED.
_PLAYED_STATUSES = {"IN_PLAY", "PAUSED", "FINISHED", "SUSPENDED", "AWARDED"}
#: backfill source ordering (SPEC §4): FIFA pages/PDFs first (likeliest to vanish
#: post-tournament, brief §12.8), then press, then the API supplements. fdorg
#: rides in the FIFA pass because its spine is needed to resolve the other ids.
_BACKFILL_PRIORITY: list[tuple[str, tuple[str, ...]]] = [
    ("fifa", ("fdorg", "fifa_web", "fifa_pdf")),
    ("press", ("bbc", "guardian", "espn", "wikipedia")),
    ("supplement", ("apifootball", "tsdb")),
]


def _status_from_writes(new_writes: list[tuple[str, Path, bool]]) -> str:
    if not new_writes:
        return "ok (no payload)"
    written = sum(1 for _, _, w in new_writes if w)
    if written:
        return f"written ({written}/{len(new_writes)} new)"
    return "skipped (idempotent)"


def _wc_universe(fixtures: list[dict], since: str | None = None) -> list[dict]:
    """Resolve the WC match universe from fdorg fixtures (SPEC §8 / §4).

    With ``since`` (ISO date), keep matches with ``utcDate >= since`` (the
    ``archive --since`` / optional ``daily --since`` semantics). Without it, keep
    every *played* match (``daily``/``backfill`` default). Fixtures with no id
    are always dropped.
    """
    out: list[dict] = []
    for match in fixtures:
        if match.get("id") is None:
            continue
        if since is not None:
            if (match.get("utcDate") or "") >= since:
                out.append(match)
        elif (match.get("status") or "").upper() in _PLAYED_STATUSES:
            out.append(match)
    return out


def _archive_one_match(match_id, store, fetcher, sources_path=None, only=None):
    """Fetch every configured source for ``match_id``; echo a per-source summary.

    ``only`` (a set of source_ids) restricts the pass to those sources — used by
    ``backfill`` to run FIFA sources before press (SPEC §4 link-rot priority) and
    by ``daily`` to archive the non-spine sources separately from the spine
    refresh. ``None`` (default) runs every configured source, unchanged.

    Returns the list of ``(source_id, status)`` rows (also printed).
    """
    spine = _load_spine(match_id)
    ids = (spine or {}).get("source_ids", {}) or {}
    rows: list[tuple[str, str]] = []
    typer.echo(f"archive match {match_id} (spine: {'found' if spine else 'none'})")
    for source_id in load_sources(sources_path):
        if only is not None and source_id not in only:
            continue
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
    universe = _wc_universe(fixtures, since)
    typer.echo(f"archive --since {since}: {len(universe)}/{len(fixtures)} WC matches")
    for fixture in universe:
        _archive_one_match(match_id_for(fixture["id"]), store, fetcher)
    raise typer.Exit(code=0)


@app.command()
def daily(
    since: str = typer.Option(
        None, "--since", help="ISO date; limit the WC universe to matches on/after it"
    ),
) -> None:
    """Daily ritual (SPEC §8): archive -> parse -> snapshot -> cluster -> commit.

    Implemented now: the archive / spine-refresh stage (M0). ``parse``,
    ``snapshot queue`` and ``cluster`` are later milestones (M2/M3) and are
    clearly-marked no-op stage hooks. The git commit of ``data/spine`` is done by
    the Actions workflow (SPEC §9 boundary: Actions only ever touches ``data/``),
    NOT here, so ``wdp daily`` is safe to run in CI.

    Scope depends on the private archive (``WDP_RAW_ARCHIVE_PATH``, SPEC §9):
    - configured  -> full pass: spine refresh + all raw press/FIFA payloads.
    - unconfigured (public scheduled job) -> spine-only: the fdorg spine is
      refreshed into committed ``data/spine`` and raw press/FIFA is skipped
      (those payloads belong in the PRIVATE archive).
    """
    private = bool(os.environ.get("WDP_RAW_ARCHIVE_PATH"))
    ephemeral_root: Path | None = None
    if private:
        store = _RecordingArchiveStore()
    else:
        # fdorg still archives its raw JSON before normalizing (re-parseability,
        # SPEC §4); with no private archive that raw is written to an ephemeral
        # dir and discarded — only committed data/spine survives.
        ephemeral_root = Path(tempfile.mkdtemp(prefix="wdp-daily-ephemeral-"))
        store = _RecordingArchiveStore(root=ephemeral_root)
    fetcher = _build_fetcher()

    try:
        try:
            fdorg = FdorgFetcher(store=store, fetcher=fetcher, spine_dir=SPINE_DIR)
        except ValueError as exc:
            typer.echo(f"daily needs the fdorg spine token: {exc}", err=True)
            raise typer.Exit(code=2)

        # --- Stage 1: archive / spine refresh --------------------------------
        fixtures = fdorg.list_competition_matches("WC")
        universe = _wc_universe(fixtures, since)
        scope = "full (private archive)" if private else (
            "spine-only (private archive not configured; press/FIFA raw skipped)"
        )
        typer.echo(
            f"daily archive stage [{scope}]: {len(universe)}/{len(fixtures)} WC matches"
        )
        for fixture in universe:
            match_id = match_id_for(fixture["id"])
            try:
                _, path = fdorg.fetch_spine(fixture["id"])
                typer.echo(f"  spine {match_id} -> data/spine/{path.name}")
            except Exception as exc:  # never crash the daily run on one match
                typer.echo(f"  spine {match_id} error: {type(exc).__name__}: {exc}")
            if private:
                _archive_one_match(match_id, store, fetcher, only=_NON_SPINE_SOURCES)

        # --- Stages 2-4: later-milestone no-op hooks -------------------------
        typer.echo("daily parse stage:    TODO (M2 parsers) — no-op")
        typer.echo("daily snapshot stage: TODO (M2 snapshot queue) — no-op")
        typer.echo("daily cluster stage:  TODO (M3 clustering) — no-op")

        # --- Stage 5: commit (done by the Actions workflow, not here) --------
        typer.echo(
            "daily commit stage: handled by the Actions workflow "
            "(git add data/spine only, SPEC §9)"
        )
    finally:
        if ephemeral_root is not None:
            shutil.rmtree(ephemeral_root, ignore_errors=True)
    raise typer.Exit(code=0)


@app.command()
def backfill(
    recent: int = typer.Option(
        3, "--recent", help="live-capture pass over the N most-recent played matches"
    ),
) -> None:
    """Backfill every played WC 2026 match into the private archive (M0).

    FIFA-first ordering (SPEC §4 / brief §12.8): FIFA pages+PDFs are archived
    across all matches before press and before the API supplements, because FIFA's
    pages are the likeliest to vanish post-tournament. A final live-capture pass
    re-hits every source for the most-recent matches. Reuses the ``archive``
    per-source fetcher dispatch (``_archive_one_match``); no fetcher logic is
    duplicated. Requires the private archive (``WDP_RAW_ARCHIVE_PATH``, SPEC §9).
    """
    store = _RecordingArchiveStore()  # raises if WDP_RAW_ARCHIVE_PATH unset
    fetcher = _build_fetcher()
    try:
        fdorg = FdorgFetcher(store=store, fetcher=fetcher, spine_dir=SPINE_DIR)
    except ValueError as exc:
        typer.echo(f"backfill needs the fdorg spine token: {exc}", err=True)
        raise typer.Exit(code=2)

    fixtures = fdorg.list_competition_matches("WC")
    universe = _wc_universe(fixtures)
    universe.sort(key=lambda m: m.get("utcDate") or "")  # oldest first; recent last
    typer.echo(f"backfill: {len(universe)} played WC 2026 matches (FIFA-first)")

    for label, group in _BACKFILL_PRIORITY:
        typer.echo(f"backfill pass: {label} [{', '.join(group)}]")
        only = set(group)
        for fixture in universe:
            _archive_one_match(match_id_for(fixture["id"]), store, fetcher, only=only)

    recent_matches = universe[-recent:] if recent > 0 else []
    if recent_matches:
        typer.echo(
            f"backfill live-capture pass: {len(recent_matches)} most-recent "
            "matches [all sources]"
        )
        for fixture in recent_matches:
            _archive_one_match(match_id_for(fixture["id"]), store, fetcher)
    raise typer.Exit(code=0)


@app.command(name="capture-draw")
def capture_draw() -> None:
    """Archive FIFA's published 2026 draw-procedure pages (brief §12.8).

    Reads the ``capture`` block of ``rules/draw-2026.yaml`` (archive match_id,
    source_id, page URLs) and archives each page into the private raw archive,
    one slot per page. FIFA's procedural pages tend to vanish post-tournament, so
    they are captured now; the archived pages feed the ``rules/draw-2026.yaml``
    pot/procedure fields (still TBD). Honest no-op until real URLs are confirmed:
    ``pages: []`` (the current state) reports nothing to capture and exits 0.
    """
    rules = yaml.safe_load(DRAW_RULES_FILE.read_text()) or {}
    capture = rules.get("capture") or {}
    pages = capture.get("pages") or []
    match_id = capture.get("archive_match_id", "draw-2026")
    source_id = capture.get("source_id", "fifa_draw")
    if not pages:
        typer.echo(
            "capture-draw: no confirmed draw-procedure URLs in "
            "rules/draw-2026.yaml (capture.pages is empty — TBD)"
        )
        raise typer.Exit(code=0)

    store = _RecordingArchiveStore()  # raises if WDP_RAW_ARCHIVE_PATH unset
    fetcher = _build_fetcher()
    typer.echo(f"capture-draw: archiving {len(pages)} draw-procedure page(s)")
    for i, url in enumerate(pages):
        slot = f"{source_id}/{i:02d}"  # one slot per page (per-doc idempotency)
        ext = "pdf" if url.lower().split("?")[0].endswith(".pdf") else "html"
        try:
            response = fetcher.get(url)
            _, written = store.save(match_id, slot, response.content, ext)
            status = "written" if written else "skipped (idempotent)"
        except Exception as exc:
            status = f"error: {type(exc).__name__}: {exc}"
        typer.echo(f"  {url} {status}")
    raise typer.Exit(code=0)


if __name__ == "__main__":
    app()
