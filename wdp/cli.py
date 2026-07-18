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
import time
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
from wdp.archive.resolve import resolve_spine_source_ids
from wdp.archive.sources import load_sources
from wdp.archive.snapshot import SnapshotQueue, SnapshotResult
from wdp.archive.store import ArchiveStore
from wdp.archive.tsdb import TsdbFetcher
from wdp.archive.wikipedia import WikipediaFetcher
from wdp.claim import claims_to_jsonl, read_claims_jsonl, write_claims_jsonl
from wdp.cluster import cluster
from wdp.cluster.store import write_clusters_json
from wdp.extract import (
    ExtractionError,
    build_providers,
    compare,
    get_extractor_names,
)
from wdp.extract.store import ClusterExtraction, MatchExtraction, write_extraction
from wdp.parsers.driver import INCIDENT_PARSERS, merge_claims, parse_source
from wdp.canon import (
    build_match,
    incidents_to_yaml,
    read_assessments,
    read_incidents_yaml,
)
from wdp.entities import EntityResolver
from wdp.review.decisions import read_decisions_file
from wdp.score import load_scoring_config, score_match, write_match_score

load_dotenv()

app = typer.Typer(help="Whistle Data Project pipeline", no_args_is_help=True)

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = REPO_ROOT / "rules" / "sources.yaml"
SCORING_FILE = REPO_ROOT / "rules" / "scoring.yaml"
DRAW_RULES_FILE = REPO_ROOT / "rules" / "draw-2026.yaml"
#: Committed spine location (SPEC §1). Overridable in tests.
SPINE_DIR = REPO_ROOT / "data" / "spine"
#: Committed canonical claims (SPEC §1: data/claims/{match_id}/{source_id}.jsonl).
CLAIMS_DIR = REPO_ROOT / "data" / "claims"
#: Committed candidate clusters (SPEC §1: data/clusters/{match_id}.json).
CLUSTERS_DIR = REPO_ROOT / "data" / "clusters"
#: Committed shadow-score output (SPEC §1 score/: certainty tiers, shadow mode).
SCORE_DIR = REPO_ROOT / "data" / "score"
#: Local extraction output (SPEC §1: build/ is gitignored; extraction is local).
EXTRACT_DIR = REPO_ROOT / "build" / "extract"
#: Human review record (SPEC §3.5: data/decisions/{match_id}.yaml).
DECISIONS_DIR = REPO_ROOT / "data" / "decisions"
#: Canonical incidents built by `wdp canon` (SPEC §3.4: data/incidents/{match}.yaml).
INCIDENTS_DIR = REPO_ROOT / "data" / "incidents"
#: Alias registry (SPEC §2: canonical entity ids).
ALIASES_FILE = REPO_ROOT / "data" / "aliases.yaml"
#: Golden fixtures (SPEC §4: fixtures define correctness).
FIXTURES_DIR = REPO_ROOT / "fixtures"
#: Default number of Wayback retries per URL before a claim is marked ``failed``.
SNAPSHOT_RETRIES = 3
#: ``retrieved_at`` stamped on claims parsed by the daily full-corpus pass.
PARSE_RETRIEVED_AT = "2026-07-17T19:20:00Z"


def _snapshot_sleep(seconds: float) -> None:
    """Backoff wait for the snapshot queue (module seam so tests inject a no-op)."""
    time.sleep(seconds)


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


def _latest_archived_raw(match_id: str, source_id: str, ext: str) -> str | None:
    """Read the latest archived raw for ``(match, source)`` from the private archive.

    Layout SPEC §1: ``{WDP_RAW_ARCHIVE_PATH}/{match_id}/{source_id}/{timestamp}.{ext}``.
    Returns ``None`` if the archive is unconfigured or has no payload for the source.
    """
    root = os.environ.get("WDP_RAW_ARCHIVE_PATH")
    if not root:
        return None
    src_dir = Path(root) / match_id / source_id
    if not src_dir.is_dir():
        return None
    payloads = sorted(
        p for p in src_dir.iterdir() if p.is_file() and not p.name.endswith(".sha256")
    )
    return payloads[-1].read_text(encoding="utf-8") if payloads else None


def _load_raw_for_source(match_id: str, source_id: str, ext: str, raw_dir: Path | None) -> str | None:
    """Locate one source's archived raw: an explicit flat ``raw_dir`` else the private archive.

    ``raw_dir`` is the fixtures/offline shape (``{raw_dir}/{source_id}.{ext}``); without it the
    private raw archive (``WDP_RAW_ARCHIVE_PATH``) is consulted for the latest payload.
    """
    if raw_dir is not None:
        candidate = raw_dir / f"{source_id}.{ext}"
        return candidate.read_text(encoding="utf-8") if candidate.is_file() else None
    return _latest_archived_raw(match_id, source_id, ext)


def _parse_match_claims(
    match_id: str, retrieved_at: str, raw_dir: Path | None
) -> tuple[dict[str, list], list]:
    """Run every incident parser for ``match_id`` over its archived raw; merge.

    Returns ``(per_source_claims, merged_claims)``. A source with no raw payload or a
    parser error is skipped (never fatal — SPEC §8 / PLAN T2.9 "errors logged, never
    fatal"); the reason is echoed. ``merged_claims`` is the deterministic union.
    """
    per_source: dict[str, list] = {}
    for source_id, (_module, ext) in INCIDENT_PARSERS.items():
        raw = _load_raw_for_source(match_id, source_id, ext, raw_dir)
        if raw is None:
            typer.echo(f"  {source_id:12} skip: no archived raw")
            continue
        try:
            claims = parse_source(source_id, raw, match_id=match_id, retrieved_at=retrieved_at)
        except Exception as exc:  # parser error: report, never crash the pass
            typer.echo(f"  {source_id:12} error: {type(exc).__name__}: {exc}")
            continue
        per_source[source_id] = claims
        typer.echo(f"  {source_id:12} {len(claims)} claim(s)")
    return per_source, merge_claims(per_source)


@app.command()
def claims(
    match: str = typer.Option(..., "--match", help="match_id, e.g. fd537409"),
    raw_dir: str = typer.Option(
        None,
        "--raw-dir",
        help="flat dir of {source}.{ext} raw (defaults to the private archive; "
        "pass a fixtures raw dir to parse offline)",
    ),
    fixtures: bool = typer.Option(
        False, "--fixtures", help="read raw from fixtures/{match}/raw (offline shortcut)"
    ),
    retrieved_at: str = typer.Option(
        "2026-07-17T19:20:00Z", "--retrieved-at", help="stamp recorded on each claim"
    ),
    check: bool = typer.Option(
        False, "--check", help="compare merged output against fixtures/{match}/golden/claims.jsonl"
    ),
    write: bool = typer.Option(
        True, "--write/--no-write", help="write data/claims/{match}/{source}.jsonl + claims.jsonl"
    ),
) -> None:
    """Parse every source's archived raw for a match into a merged ``claims.jsonl`` (M2 box 1).

    Runs all per-source incident parsers (bbc/guardian/espn/wikipedia/tsdb; fifa_web carries
    the referee crew, not incidents) over the match's archived raw and merges them into the
    deterministic per-match claim set (SPEC §4 "fixtures define correctness"). Writes the
    per-source ``data/claims/{match}/{source}.jsonl`` and the merged
    ``data/claims/{match}/claims.jsonl`` unless ``--no-write``. ``--check`` asserts the merged
    output reproduces the fixture golden byte-for-byte.
    """
    resolved_raw_dir: Path | None = None
    if fixtures:
        resolved_raw_dir = FIXTURES_DIR / match / "raw"
    elif raw_dir:
        resolved_raw_dir = Path(raw_dir)

    typer.echo(f"claims {match} (raw: {resolved_raw_dir or 'private archive'})")
    per_source, merged = _parse_match_claims(match, retrieved_at, resolved_raw_dir)
    merged_text = claims_to_jsonl(merged)
    typer.echo(f"  merged: {len(merged)} claim(s) from {len(per_source)} source(s)")

    if write:
        for source_id, source_claims in per_source.items():
            write_claims_jsonl(source_claims, match, source_id, root=CLAIMS_DIR)
        merged_path = CLAIMS_DIR / match / "claims.jsonl"
        merged_path.parent.mkdir(parents=True, exist_ok=True)
        merged_path.write_text(merged_text, encoding="utf-8")
        typer.echo(f"  wrote {merged_path}")

    if check:
        golden = FIXTURES_DIR / match / "golden" / "claims.jsonl"
        if not golden.is_file():
            typer.echo(f"  check: no golden at {golden}", err=True)
            raise typer.Exit(code=2)
        if merged_text == golden.read_text(encoding="utf-8"):
            typer.echo("  check: OK (merged == golden)")
        else:
            typer.echo("  check: MISMATCH (merged != golden)", err=True)
            raise typer.Exit(code=1)
    raise typer.Exit(code=0)


def _build_snapshot_queue(retries: int) -> SnapshotQueue:
    """Snapshot queue sharing the CLI fetcher seam, with an injectable backoff sleep.

    ``sleep`` resolves ``_snapshot_sleep`` from module globals at call time so tests
    that monkeypatch ``cli._snapshot_sleep`` disable real waiting.
    """
    return SnapshotQueue(
        fetcher=_build_fetcher(),
        retries=retries,
        sleep=lambda seconds: _snapshot_sleep(seconds),
    )


def _iter_claims_files(root: Path, match: str | None):
    """Yield every committed ``*.jsonl`` under ``data/claims`` (optionally one match).

    Covers both the merged ``claims.jsonl`` and the per-source ``{source}.jsonl`` so
    the ``archive_status`` machine is advanced consistently across every copy of a
    claim. Missing dirs yield nothing (never a crash).
    """
    if match is not None:
        match_dirs = [root / match]
    elif root.is_dir():
        match_dirs = [d for d in sorted(root.iterdir()) if d.is_dir()]
    else:
        match_dirs = []
    for match_dir in match_dirs:
        if not match_dir.is_dir():
            continue
        for path in sorted(match_dir.glob("*.jsonl")):
            yield path


def _snapshot_claims_files(
    queue: SnapshotQueue, root: Path, match: str | None, *, retry: bool
) -> SnapshotResult:
    """Drive the snapshot queue over the committed claim files under ``root``.

    Each file is read, its claims' ``archive_status`` machine advanced in place, and
    the file rewritten deterministically. A per-file read/parse error is logged and
    skipped — one bad file never aborts the pass (SPEC §8: never fatal).
    """
    total = SnapshotResult()
    for path in _iter_claims_files(root, match):
        try:
            claims = read_claims_jsonl(path)
        except Exception as exc:  # unreadable/corrupt file: report, skip, never crash
            typer.echo(f"  {path} error: {type(exc).__name__}: {exc}")
            continue
        if not claims:
            continue
        res = queue.process(claims, retry=retry)
        path.write_text(claims_to_jsonl(claims), encoding="utf-8")
        total.snapshotted += res.snapshotted
        total.failed += res.failed
        total.skipped += res.skipped
        total.attempts += res.attempts
        total.failures.extend(res.failures)
        rel = path.relative_to(root)
        typer.echo(
            f"  {str(rel):28} snapshotted={res.snapshotted} "
            f"failed={res.failed} skipped={res.skipped}"
        )
    return total


@app.command()
def snapshot(
    match: str = typer.Option(
        None, "--match", help="restrict to data/claims/{match} (default: all matches)"
    ),
    retry: bool = typer.Option(
        False,
        "--retry",
        help="re-process failed AND pending claims (recovers earlier 503s); "
        "without it only pending claims are attempted",
    ),
    retries: int = typer.Option(
        SNAPSHOT_RETRIES, "--retries", help="Wayback retries per URL before 'failed'"
    ),
) -> None:
    """Submit claim source URLs to the archive.org Wayback machine (SPEC §3.2 / §8).

    Drives each claim's ``archive_status`` state machine (``pending`` -> ``snapshotted``
    on capture, -> ``failed`` after retries) mutating ONLY ``archive_status`` /
    ``archived_url``. ``--retry`` re-attempts ``failed`` items too, so a URL that 503'd
    on an earlier pass can recover. A failed capture is logged, never fatal.
    """
    queue = _build_snapshot_queue(retries)
    typer.echo(
        f"snapshot {'--retry ' if retry else ''}"
        f"(scope: {match or 'all matches'} under {CLAIMS_DIR})"
    )
    total = _snapshot_claims_files(queue, CLAIMS_DIR, match, retry=retry)
    typer.echo(
        f"snapshot done: snapshotted={total.snapshotted} failed={total.failed} "
        f"skipped={total.skipped} (http attempts={total.attempts})"
    )
    raise typer.Exit(code=0)


def _write_spine_with_source_ids(match_id: str, spine: dict) -> Path:
    """Persist ``spine`` (with its merged ``source_ids``) back to data/spine/.

    Same formatting as fdorg.write_spine (indent=2, key order preserved) so a
    resolved spine round-trips cleanly through the daily refresh.
    """
    path = SPINE_DIR / f"{match_id}.json"
    path.write_text(json.dumps(spine, indent=2, sort_keys=False) + "\n")
    return path


def _resolve_one_match(match_id, fetcher, only=None):
    """Discover press ids for ``match_id`` and merge them into its spine source_ids.

    Merge semantics: resolved ids are added; a resolver that returns None (a legit
    gap) never deletes an existing id and never fabricates one. Returns the list of
    :class:`Resolution` rows (also printed). The spine is rewritten only when at
    least one new id was resolved.
    """
    spine = _load_spine(match_id)
    if spine is None:
        typer.echo(f"resolve {match_id}: no committed spine (data/spine/{match_id}.json)")
        return []
    results = resolve_spine_source_ids(spine, fetcher=fetcher, only=only)
    existing = dict(spine.get("source_ids") or {})
    resolved = 0
    typer.echo(f"resolve {match_id}:")
    for r in results:
        if r.resolved:
            existing[r.key] = r.value
            resolved += 1
            typer.echo(f"  {r.source_id:12} resolved {r.key}={r.value}")
        else:
            typer.echo(f"  {r.source_id:12} gap: {r.reason}")
    if resolved:
        spine["source_ids"] = existing
        _write_spine_with_source_ids(match_id, spine)
        typer.echo(f"  -> {resolved} id(s) written to data/spine/{match_id}.json")
    else:
        typer.echo("  -> no ids resolved (spine unchanged)")
    return results


@app.command()
def resolve(
    match: str = typer.Option(None, "--match", help="match_id, e.g. fd537409"),
    since: str = typer.Option(
        None, "--since", help="ISO date; resolve every committed spine with utc_date >= this"
    ),
    source: list[str] = typer.Option(
        None,
        "--source",
        help="restrict to these resolvers (default: espn, tsdb, wikipedia, guardian)",
    ),
) -> None:
    """Discover per-match press ids into data/spine/{match}.source_ids (SPEC §2/§4).

    The press fetchers each need a per-match id (espn event id, tsdb event id,
    wikipedia page title, guardian slug) that is NOT derivable from the fdorg spine.
    Each resolver hits a public search/scoreboard endpoint through the shared
    rate-limited Fetcher and matches the day's fixtures to the spine by (date, team
    names). Unresolvable sources are recorded as gaps (None), never fabricated. Run
    this before ``wdp archive`` / ``wdp backfill`` so the press sources fetch.
    """
    if bool(match) == bool(since):
        typer.echo("resolve: pass exactly one of --match or --since", err=True)
        raise typer.Exit(code=2)

    fetcher = _build_fetcher()
    only = tuple(source) if source else None

    if match:
        _resolve_one_match(match, fetcher, only)
        raise typer.Exit(code=0)

    # --since: resolve every committed spine on/after the date (offline universe —
    # a match with no spine has nothing to resolve yet).
    spines = sorted(SPINE_DIR.glob("*.json")) if SPINE_DIR.is_dir() else []
    universe = [
        p.stem
        for p in spines
        if (json.loads(p.read_text()).get("utc_date") or "") >= since
    ]
    typer.echo(f"resolve --since {since}: {len(universe)} committed spine(s)")
    for match_id in universe:
        _resolve_one_match(match_id, fetcher, only)
    raise typer.Exit(code=0)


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


def _cluster_and_score_match(match_id: str):
    """Cluster + shadow-score a match's committed merged claims (SPEC §5, §3.4).

    Reads ``data/claims/{match_id}/claims.jsonl``, clusters it, then scores every
    cluster into an evidence vector (tier + coverage inputs) using the source
    registry (``base_trust``, E7 quorum), ``rules/scoring.yaml`` thresholds, and
    the committed spine (consistency). Returns ``(clusters, match_score)`` or
    ``None`` when the match has no merged claims (nothing to cluster).
    """
    merged_path = CLAIMS_DIR / match_id / "claims.jsonl"
    if not merged_path.is_file():
        return None
    claims = read_claims_jsonl(merged_path)
    if not claims:
        return None
    clusters = cluster(claims, match_id=match_id)
    sources = load_sources(SOURCES_FILE)
    config = load_scoring_config(SCORING_FILE)
    spine = _load_spine(match_id)
    match_score = score_match(
        match_id, clusters, claims, sources=sources, config=config, spine=spine
    )
    return clusters, match_score


@app.command(name="cluster")
def cluster_cmd(
    match: str = typer.Option(..., "--match", help="match_id, e.g. fd537409"),
    write: bool = typer.Option(
        True, "--write/--no-write", help="write data/clusters/{match}.json + data/score/{match}.json"
    ),
) -> None:
    """Cluster + shadow-score a match's committed claims (M3, SPEC §5 / §3.4).

    Groups ``data/claims/{match}/claims.jsonl`` into candidate incidents and runs
    the SHADOW scorer over them (informational tiers, SPEC §3.4). Writes the
    candidate clusters to ``data/clusters/{match}.json`` and the evidence vectors +
    coverage density to ``data/score/{match}.json`` unless ``--no-write``.
    """
    typer.echo(f"cluster {match}")
    result = _cluster_and_score_match(match)
    if result is None:
        typer.echo(f"  no merged claims at {CLAIMS_DIR / match / 'claims.jsonl'}")
        raise typer.Exit(code=0)
    clusters, match_score = result
    cd = match_score.coverage_density
    typer.echo(
        f"  {len(clusters)} cluster(s); coverage: {cd.n_sources} source(s), "
        f"mean_attestations={cd.mean_attestations_per_cluster}, "
        f"quorum_share={cd.quorum_share}, tiers={cd.tier_counts}"
    )
    if write:
        cpath = write_clusters_json(clusters, match, root=CLUSTERS_DIR)
        spath = write_match_score(match_score, root=SCORE_DIR)
        typer.echo(f"  wrote {cpath}")
        typer.echo(f"  wrote {spath}")
    raise typer.Exit(code=0)


def _extract_runner():
    """Seam for offline tests (SPEC §10): return a provider Runner or None.

    ``None`` selects each provider's default subprocess runner (real ``claude`` /
    ``codex`` / ``ollama`` CLIs). Tests monkeypatch this to inject a fake runner so
    the full prompt→parse→validate path runs offline with no CLI installed.
    """
    return None


def _load_match_claims(match_id: str):
    """Load a match's claims: committed merged claims, else the golden fixture.

    ``wdp extract`` runs locally over whatever claims are available: the committed
    ``data/claims/{match}/claims.jsonl`` in production, falling back to
    ``fixtures/{match}/golden/claims.jsonl`` (SPEC §4: fixtures define correctness)
    so extraction is exercisable against a fixture match offline.
    """
    merged = CLAIMS_DIR / match_id / "claims.jsonl"
    if merged.is_file():
        claims = read_claims_jsonl(merged)
        if claims:
            return claims
    golden = FIXTURES_DIR / match_id / "golden" / "claims.jsonl"
    if golden.is_file():
        return read_claims_jsonl(golden)
    return []


@app.command(name="extract")
def extract_cmd(
    match: str = typer.Option(..., "--match", help="match_id, e.g. fd537409"),
    write: bool = typer.Option(
        True, "--write/--no-write", help="write build/extract/{match}.json"
    ),
) -> None:
    """Extract IncidentDrafts per cluster from the configured providers (M4, SPEC §6).

    LOCAL step (SPEC §8: extraction never runs in the Actions daily ritual). For
    each candidate cluster of the match, every ``WDP_EXTRACTORS`` provider drafts an
    :class:`~wdp.extract.IncidentDraft` (strict-schema-validated, SPEC §3.7); the
    informational consensus comparator (SPEC §6) reports field-level diffs. Output
    goes to ``build/extract/{match}.json`` (gitignored) unless ``--no-write``.
    """
    names = get_extractor_names()
    typer.echo(f"extract {match} (extractors: {', '.join(names)})")
    claims = _load_match_claims(match)
    if not claims:
        typer.echo(f"  no claims for {match} (data/claims or fixtures golden)")
        raise typer.Exit(code=0)

    clusters = cluster(claims, match_id=match)
    spine = _load_spine(match)
    by_id = {c.claim_id: c for c in claims}
    providers = build_providers(names, runner=_extract_runner())

    cluster_extractions: list[ClusterExtraction] = []
    for cl in sorted(clusters, key=lambda c: c.cluster_key):
        members = [by_id[cid] for cid in cl.claim_ids if cid in by_id]
        drafts = {}
        failures = {}
        for provider in providers:
            try:
                drafts[provider.name] = provider.extract(match, members, spine)
            except ExtractionError as exc:  # SPEC §3.7 ⇒ Tier B routing signal
                failures[provider.name] = str(exc)
        report = compare(drafts) if drafts else None
        cluster_extractions.append(
            ClusterExtraction(
                cluster_key=cl.cluster_key,
                drafts=drafts,
                failures=failures,
                consensus=report,
            )
        )

    n_drafts = sum(len(ce.drafts) for ce in cluster_extractions)
    n_disagree = sum(
        1 for ce in cluster_extractions if ce.consensus and ce.consensus.tier_b_signal
    )
    n_fail = sum(len(ce.failures) for ce in cluster_extractions)
    typer.echo(
        f"  {len(cluster_extractions)} cluster(s); {n_drafts} draft(s); "
        f"{n_disagree} consensus mismatch(es); {n_fail} provider failure(s)"
    )
    for ce in cluster_extractions:
        if ce.consensus and ce.consensus.tier_b_signal:
            fields = ", ".join(d.field for d in ce.consensus.disagreements())
            typer.echo(f"  ~ {ce.cluster_key[:12]} disagree on: {fields} (Tier B signal)")

    if write:
        extraction = MatchExtraction(
            match_id=match, extractors=names, clusters=cluster_extractions
        )
        path = write_extraction(extraction, root=EXTRACT_DIR)
        typer.echo(f"  wrote {path}")
    raise typer.Exit(code=0)


@app.command(name="review")
def review_cmd(
    match: str = typer.Option(..., "--match", help="match_id, e.g. fd537409"),
    host: str = typer.Option("127.0.0.1", "--host", help="bind host (localhost only)"),
    port: int = typer.Option(8765, "--port", help="bind port"),
) -> None:
    """Start the local review UI for a match (M4, SPEC §7: FastAPI + HTMX, localhost).

    Serves the queue view — candidate clusters ordered Tier C first, each claim's
    quote + source badge + archive link — reading through the minimal DuckDB loader
    (PLAN A6). Single process; Ctrl-C to stop.
    """
    import uvicorn

    from wdp.review import create_app

    typer.echo(f"wdp review {match} — http://{host}:{port}")
    uvicorn.run(create_app(match), host=host, port=port, log_level="warning")


def _load_match_decisions(match_id: str):
    """A match's decisions: committed record, else the golden fixture (offline).

    Mirrors :func:`_load_match_claims`: ``data/decisions/{match}.yaml`` in
    production, falling back to ``fixtures/{match}/golden/decisions.yaml`` so canon
    is exercisable against a fixture match offline (SPEC §4).
    """
    committed = DECISIONS_DIR / f"{match_id}.yaml"
    if committed.is_file():
        return read_decisions_file(committed)
    return read_decisions_file(FIXTURES_DIR / match_id / "golden" / "decisions.yaml")


@app.command(name="canon")
def canon_cmd(
    match: str = typer.Option(..., "--match", help="match_id, e.g. fd537409"),
    check: bool = typer.Option(
        False, "--check", help="compare built incidents against fixtures/{match}/golden/incidents.yaml"
    ),
    write: bool = typer.Option(
        True, "--write/--no-write", help="write data/incidents/{match}.yaml"
    ),
) -> None:
    """Build canonical incidents from decisions + immutable claims (M4 T4.7-T4.8).

    Reads the human review record (``data/decisions/{match}.yaml``, else the golden
    fixture) and the immutable claims, then emits SPEC §3.4 incidents — one per
    ``approve`` decision, ``incident_id`` from the recorded ``incident_seq``, citations
    referencing only the immutable member claims (E1), evidence from the shadow scorer.
    Writes ``data/incidents/{match}.yaml`` unless ``--no-write``; ``--check`` asserts the
    build reproduces the fixture golden. Assessments (SPEC §3.6) are reported side by
    side, never folded into an incident.
    """
    claims = _load_match_claims(match)
    if not claims:
        typer.echo(f"  no claims for {match}", err=True)
        raise typer.Exit(code=2)
    decisions = _load_match_decisions(match)
    resolver = EntityResolver.load(ALIASES_FILE)
    sources = load_sources(SOURCES_FILE)
    config = load_scoring_config(SCORING_FILE)
    spine = _load_spine(match)

    incidents = build_match(
        match, claims, decisions,
        resolver=resolver, sources=sources, config=config, spine=spine,
    )
    assessments = read_assessments(match, REPO_ROOT / "data" / "assessments")
    typer.echo(
        f"canon {match}: {len(incidents)} incident(s) from "
        f"{sum(1 for d in decisions if d.action == 'approve')} approval(s); "
        f"{len(assessments)} assessment(s) (side-by-side)"
    )

    if write:
        path = INCIDENTS_DIR / f"{match}.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(incidents_to_yaml(incidents), encoding="utf-8")
        typer.echo(f"  wrote {path}")

    if check:
        golden = FIXTURES_DIR / match / "golden" / "incidents.yaml"
        if not golden.is_file():
            typer.echo(f"  check: no golden at {golden}", err=True)
            raise typer.Exit(code=2)
        if read_incidents_yaml(golden) == incidents:
            typer.echo("  check: OK (incidents == golden)")
        else:
            typer.echo("  check: MISMATCH (incidents != golden)", err=True)
            raise typer.Exit(code=1)
    raise typer.Exit(code=0)


@app.command()
def daily(
    since: str = typer.Option(
        None, "--since", help="ISO date; limit the WC universe to matches on/after it"
    ),
) -> None:
    """Daily ritual (SPEC §8): archive -> parse -> snapshot -> cluster -> commit.

    Implemented now: archive / spine-refresh (M0), full-corpus parse into
    ``data/claims`` and the archive.org snapshot queue (M2), and clustering +
    shadow scoring (M3) into ``data/clusters`` + ``data/score``. Per-match parse
    errors and per-URL snapshot failures are logged and skipped — never fatal. No
    extraction / canon / build runs here (those are local, SPEC §8). The git
    commit of ``data/spine`` + ``data/claims`` + ``data/clusters`` + ``data/score``
    is done by the Actions workflow (SPEC §9 boundary: Actions only ever touches
    ``data/``, never decisions/aliases/rules), NOT here, so ``wdp daily`` is safe
    to run in CI.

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
        match_ids: list[str] = []
        for fixture in universe:
            match_id = match_id_for(fixture["id"])
            match_ids.append(match_id)
            try:
                _, path = fdorg.fetch_spine(fixture["id"])
                typer.echo(f"  spine {match_id} -> data/spine/{path.name}")
            except Exception as exc:  # never crash the daily run on one match
                typer.echo(f"  spine {match_id} error: {type(exc).__name__}: {exc}")
            if private:
                _archive_one_match(match_id, store, fetcher, only=_NON_SPINE_SOURCES)

        # --- Stage 2: parse every archived match into data/claims ------------
        # Full-corpus parse (SPEC §8 / PLAN T2.9): parse each match's archived raw
        # into a merged claims.jsonl. Per-match errors are logged and skipped —
        # never fatal. Spine-only mode has no private raw, so nothing parses.
        typer.echo("daily parse stage:")
        parsed = 0
        for match_id in match_ids:
            # A fixture match is parsed from its hand-saved fixtures/{match}/raw
            # (the golden source set), never the private archive — otherwise a
            # daily run silently downgrades a golden to whatever raw the archive
            # happens to hold (SPEC §4: fixtures define correctness).
            fixture_raw = FIXTURES_DIR / match_id / "raw"
            parse_raw_dir = fixture_raw if fixture_raw.is_dir() else None
            try:
                per_source, merged = _parse_match_claims(
                    match_id, PARSE_RETRIEVED_AT, parse_raw_dir
                )
            except Exception as exc:  # defensive: a whole-match crash stays non-fatal
                typer.echo(f"  {match_id} error: {type(exc).__name__}: {exc}")
                continue
            if not merged:
                continue
            for source_id, source_claims in per_source.items():
                write_claims_jsonl(source_claims, match_id, source_id, root=CLAIMS_DIR)
            merged_path = CLAIMS_DIR / match_id / "claims.jsonl"
            merged_path.parent.mkdir(parents=True, exist_ok=True)
            merged_path.write_text(claims_to_jsonl(merged), encoding="utf-8")
            typer.echo(f"  {match_id}: {len(merged)} merged claim(s) -> {merged_path}")
            parsed += 1
        typer.echo(f"daily parse stage done: {parsed} match(es) with claims")

        # --- Stage 3: snapshot claim source URLs (archive.org Wayback) -------
        # Scoped to THIS run's matches so the daily job never re-snapshots the whole
        # committed corpus; a failed capture flips a claim to 'failed' (non-fatal),
        # recoverable later via `wdp snapshot --retry`.
        typer.echo("daily snapshot stage:")
        snap_queue = _build_snapshot_queue(SNAPSHOT_RETRIES)
        snap_total = SnapshotResult()
        for match_id in match_ids:
            res = _snapshot_claims_files(snap_queue, CLAIMS_DIR, match_id, retry=False)
            snap_total.snapshotted += res.snapshotted
            snap_total.failed += res.failed
        typer.echo(
            f"daily snapshot stage done: snapshotted={snap_total.snapshotted} "
            f"failed={snap_total.failed}"
        )

        # --- Stage 4: cluster + shadow score (M3) ----------------------------
        # Cluster each match's merged claims into candidate incidents (SPEC §5)
        # and run the SHADOW scorer over them (informational tiers + coverage
        # density, SPEC §3.4/§8). Deterministic + offline; per-match errors are
        # logged and skipped (never fatal). Output goes to committed data/clusters
        # + data/score, which the Actions workflow stages (SPEC §9).
        typer.echo("daily cluster stage:")
        clustered = 0
        for match_id in match_ids:
            try:
                result = _cluster_and_score_match(match_id)
            except Exception as exc:  # defensive: a whole-match crash stays non-fatal
                typer.echo(f"  {match_id} error: {type(exc).__name__}: {exc}")
                continue
            if result is None:
                continue
            clusters_, match_score = result
            write_clusters_json(clusters_, match_id, root=CLUSTERS_DIR)
            write_match_score(match_score, root=SCORE_DIR)
            cd = match_score.coverage_density
            typer.echo(
                f"  {match_id}: {len(clusters_)} cluster(s), "
                f"quorum_share={cd.quorum_share}, tiers={cd.tier_counts} "
                f"-> data/clusters + data/score"
            )
            clustered += 1
        typer.echo(
            f"daily cluster stage done: {clustered} match(es) clustered + scored (shadow)"
        )

        # --- Stage 5: commit (done by the Actions workflow, not here) --------
        typer.echo(
            "daily commit stage: handled by the Actions workflow "
            "(git add data/spine + data/claims + data/clusters + data/score, SPEC §9)"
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


@app.command(name="build")
def build_cmd(
    db: str = typer.Option(
        None, "--db", help="output DuckDB path (default build/wdp.duckdb; ':memory:' for a dry run)"
    ),
    data_root: str = typer.Option(
        None, "--data-root", help="data/ root to rebuild from (default repo data/)"
    ),
    dist: str = typer.Option(
        None, "--dist", help="dist/ root for the published dataset (default repo dist/)"
    ),
    export: bool = typer.Option(
        True, "--export/--no-export", help="export dist/data parquet + docs (SPEC §8 step 3)"
    ),
    graph: bool = typer.Option(
        True, "--graph/--no-graph", help="project the Kuzu graph to build/graph/ (SPEC §8 step 4)"
    ),
) -> None:
    """Deterministic DuckDB rebuild + attribution + published export (M5, SPEC §8).

    Rebuilds ``build/wdp.duckdb`` from the committed text artifacts (data/ + rules/)
    — matches/claims/clusters/scores/incidents (Layer 1) plus the derived
    FAVOURS/AGAINST ``attributions`` (Layer 2, from ``rules/attribution.yaml``,
    ``ruleset_version`` stamped) — then exports the CC BY 4.0 dataset to
    ``dist/data/`` behind the SPEC §11 allowlist (parquet + README + LICENSE) and
    projects the Kuzu graph to ``build/graph/``. Build products are never committed
    except ``dist/`` (brief E5); an existing DuckDB is replaced so the result is a
    pure function of the inputs. Editing ``rules/attribution.yaml`` moves only the
    derived table (M5 box 2); a rebuild from unchanged inputs is byte-identical
    (M5 box 1).
    """
    from wdp.build import (
        TABLES,
        export_dataset,
        load_attribution_rules,
        rebuild,
    )

    db_path = db or str(REPO_ROOT / "build" / "wdp.duckdb")
    root = Path(data_root) if data_root else REPO_ROOT / "data"
    dist_root = Path(dist) if dist else REPO_ROOT / "dist"
    rules = load_attribution_rules(REPO_ROOT / "rules" / "attribution.yaml")

    con = rebuild(db_path, data_root=root, attribution_rules=rules)
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}

    typer.echo(
        f"build -> {db_path} (attribution ruleset_version={rules.ruleset_version})"
    )
    for t in TABLES:
        typer.echo(f"  {t:22s} {counts[t]:>7d}")

    if export:
        exported = export_dataset(
            con, dist_root / "data", ruleset_version=rules.ruleset_version
        )
        typer.echo(f"export -> {dist_root / 'data'} (CC BY 4.0, allowlisted)")
        for t, n in exported.items():
            typer.echo(f"  {t:22s} {n:>7d}")

    if graph:
        graph_dir = REPO_ROOT / "build" / "graph"
        try:
            from wdp.build.graph import project_graph

            gcounts = project_graph(con, graph_dir)
            typer.echo(f"graph  -> {graph_dir} (kuzu)")
            for t, n in gcounts.items():
                typer.echo(f"  {t:22s} {n:>7d}")
        except ImportError:
            typer.echo("graph  -> skipped (kuzu not installed)")

    con.close()
    raise typer.Exit(code=0)


if __name__ == "__main__":
    app()
