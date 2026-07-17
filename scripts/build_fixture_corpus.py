"""Build the committed fixture corpus (T1.1, SPEC §1 / §12.5).

Populates ``fixtures/{match_id}/raw/{source_id}.{ext}`` with REAL fetched bytes for
the three chosen WC-2026 fixture matches, and writes the normalized fdorg spine to
``data/spine/{match_id}.json``.

Design: this reuses the real, polite fetchers in :mod:`wdp.archive` (rate-limited
``Fetcher``, per-source classes) exactly as production would. Each fetcher archives
a timestamped payload to a private ``ArchiveStore`` (here a scratch dir); we then
copy that exact archived byte-for-byte payload to the stable, committed fixture
filename. Nothing is fabricated: only bytes returned by a live HTTP 200 are written.

Per-source identifiers that are NOT derivable from the fdorg spine (espn event id,
guardian slug, wikipedia title, tsdb event id, bbc cps asset id) were resolved live
and are recorded in ``MATCHES`` below with how each was discovered.

Run:  python scripts/build_fixture_corpus.py
Env:  FOOTBALL_DATA_TOKEN (required), WDP_TSDB_KEY (optional, default "123").
"""

from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from wdp.archive.base import Fetcher, ForbiddenError  # noqa: E402
from wdp.archive.bbc import BbcFetcher  # noqa: E402
from wdp.archive.espn import EspnFetcher  # noqa: E402
from wdp.archive.fdorg import FdorgFetcher, match_id_for  # noqa: E402
from wdp.archive.guardian import GuardianFetcher  # noqa: E402
from wdp.archive.store import ArchiveStore  # noqa: E402
from wdp.archive.tsdb import TsdbFetcher  # noqa: E402
from wdp.archive.wikipedia import WikipediaFetcher  # noqa: E402

FIXTURES = REPO / "fixtures"
SPINE_DIR = REPO / "data" / "spine"
SCRATCH_ARCHIVE = Path(
    os.environ.get("WDP_FIXTURE_SCRATCH")
    or "/private/tmp/claude-501/-Volumes-Projects-WhistleDataProject/"
    "46c783e2-83ae-4e77-abc5-c590ad3c8ab0/scratchpad/fixture_archive"
)

# Three chosen WC-2026 matches (fdorg ids) and their resolved per-source ids.
# tsdb_event_id=None => TheSportsDB has not ingested that match (documented gap).
MATCHES = {
    537409: {  # group-stage, VAR-eventful (England 4-2 Croatia; VAR penalty retake)
        "espn_event_id": "760437",
        "guardian_path": "2026/jun/17/england-v-croatia-world-cup-2026-live-updates",
        "wikipedia_title": "2026_FIFA_World_Cup_Group_L",
        "tsdb_event_id": "2391743",
        "bbc_live_id": "cp36z3qpzrxt",
    },
    537369: {  # quiet (Spain 0-0 Cape Verde Islands)
        "espn_event_id": "760428",
        "guardian_path": "2026/jun/15/spain-v-cape-verde-world-cup-2026-live",
        "wikipedia_title": "2026_FIFA_World_Cup_Group_H",
        "tsdb_event_id": "2391739",
        "bbc_live_id": "cr7xnk3eygxt",
    },
    537385: {  # knockout, extra time (Norway 1-2 England a.e.t., quarter-final)
        "espn_event_id": "760512",
        "guardian_path": "2026/jul/11/norway-v-england-world-cup-2026-quarter-final-live",
        "wikipedia_title": "2026_FIFA_World_Cup_knockout_stage",
        "tsdb_event_id": None,  # gap: TSDB has only 15 group-stage WC-2026 events
        "bbc_live_id": "cgl33l55100t",
    },
}


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _copy_to_fixture(archive_path: str, match_id: str, source_id: str, ext: str) -> Path:
    dest_dir = FIXTURES / match_id / "raw"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{source_id}.{ext}"
    shutil.copyfile(archive_path, dest)
    return dest


def main() -> int:
    if not os.environ.get("FOOTBALL_DATA_TOKEN"):
        print("FOOTBALL_DATA_TOKEN not set", file=sys.stderr)
        return 2

    store = ArchiveStore(root=SCRATCH_ARCHIVE)
    fetcher = Fetcher()  # shared rate limiter across all sources (polite)

    fdorg = FdorgFetcher(store, fetcher=fetcher, spine_dir=SPINE_DIR)
    espn = EspnFetcher(store, fetcher=fetcher)
    guardian = GuardianFetcher(store, fetcher=fetcher)
    wikipedia = WikipediaFetcher(store, fetcher=fetcher)
    tsdb = TsdbFetcher(store, fetcher=fetcher)
    bbc = BbcFetcher(store, fetcher=fetcher)

    for fd_id, ids in MATCHES.items():
        match_id = match_id_for(fd_id)
        print(f"\n=== {match_id} ===")

        # fdorg spine (writes data/spine/{match_id}.json + archives raw json)
        spine, spine_path = fdorg.fetch_spine(fd_id)
        raw_fdorg = sorted((SCRATCH_ARCHIVE / match_id / "fdorg").glob("*.json"))[-1]
        dest = _copy_to_fixture(str(raw_fdorg), match_id, "fdorg", "json")
        print(f"  fdorg      {dest.stat().st_size:>9} B  spine={spine_path.name} "
              f"({spine.home_team.name} v {spine.away_team.name})")

        jobs = [
            ("espn", espn, lambda: espn.fetch(match_id, ids["espn_event_id"]), "json"),
            ("guardian", guardian, lambda: guardian.fetch(match_id, ids["guardian_path"]), "html"),
            ("wikipedia", wikipedia, lambda: wikipedia.fetch(match_id, ids["wikipedia_title"]), "html"),
            ("bbc", bbc, lambda: bbc.fetch(match_id, ids["bbc_live_id"]), "html"),
        ]
        if ids["tsdb_event_id"]:
            jobs.append(
                ("tsdb", tsdb, lambda: tsdb.fetch(match_id, ids["tsdb_event_id"]), "json")
            )
        else:
            print("  tsdb       GAP  (TheSportsDB has not ingested this match)")

        for source_id, _obj, call, ext in jobs:
            try:
                result = call()
            except (ForbiddenError, Exception) as exc:  # noqa: BLE001
                print(f"  {source_id:<10} GAP  ({type(exc).__name__}: {exc})")
                continue
            dest = _copy_to_fixture(result.archive_path, match_id, source_id, ext)
            print(f"  {source_id:<10} {dest.stat().st_size:>9} B  {result.url}")

    print(f"\nretrieved_at ~ {_utcnow_iso()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
