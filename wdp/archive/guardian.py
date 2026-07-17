"""Guardian minute-by-minute live-text fetcher (SPEC §4 guardian ingestion).

guardian (Guardian Media Group, base_trust 2, ``rules/sources.yaml``) is the
independent *second* VAR attester (SPEC §4): its minute-by-minute (MBM) live blog
narrates VAR checks and overturns independently of bbc. This module is FETCH +
ARCHIVE only — parsing MBM entries into claims is milestone M2 and runs against
the archived raw, never the live page (re-parseability, SPEC §4).

Every GET is routed through the rate-limited :class:`wdp.archive.base.Fetcher`
(1 req/sec/domain, identified UA, no 403 retry — SPEC §4). The raw HTML is stored
verbatim to the private archive via :class:`wdp.archive.store.ArchiveStore` under
``{match_id}/guardian/{timestamp}.html`` before anything reads it. The same
<25-word excerpt policy as bbc applies to any later citation (E4 / SPEC §11).

url_pattern (verified live 2026-07-17 against a real WC-2026 MBM live blog):
    ``https://www.theguardian.com/football/live/{guardian_path}`` where
    ``{guardian_path}`` is the dated slug tail, e.g.
    ``2026/jul/15/england-v-argentina-world-cup-2026-semi-final-live``.
    Resolved from ``rules/sources.yaml`` at fetch time.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "guardian"
EXT = "html"


class FetchResult(BaseModel):
    """Outcome of one fetch+archive pass (the ``url`` feeds a claim's ``url``)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool  # False => identical to the latest archived payload (idempotent)


class GuardianFetcher:
    """Fetch + archive a Guardian minute-by-minute live blog.

    Fetch-only: the raw HTML is archived under the canonical fdorg ``match_id``;
    parsing is deferred to M2 and reads the archived bytes.
    """

    def __init__(
        self,
        store: ArchiveStore,
        fetcher: Fetcher | None = None,
        sources_path: str | Path | None = None,
    ):
        self._store = store
        self._fetcher = fetcher or Fetcher()
        self._sources_path = sources_path

    def resolve_url(self, guardian_path: str) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``guardian_path``."""
        return resolve_url(SOURCE_ID, self._sources_path, guardian_path=guardian_path)

    def fetch(self, match_id: str, guardian_path: str) -> FetchResult:
        """GET the MBM live blog and archive the raw HTML bytes."""
        url = self.resolve_url(guardian_path)
        response = self._fetcher.get(url)
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)
        return FetchResult(
            match_id=match_id, url=url, archive_path=str(path), written=written
        )
