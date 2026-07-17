"""BBC Sport live-text fetcher (SPEC §4 bbc ingestion).

bbc (BBC, base_trust 2, ``rules/sources.yaml``) is the *primary VAR occurrence
attester* (SPEC §4): its minute-stamped live text logs VAR checks including the
no-change outcomes other sources drop. This module is FETCH + ARCHIVE only —
parsing time-stamped entries into claims is milestone M2 (SPEC §4) and runs
against the archived raw, never the live page (re-parseability).

Every GET is routed through the rate-limited :class:`wdp.archive.base.Fetcher`
(1 req/sec/domain, identified UA, no 403 retry — SPEC §4). The raw HTML is stored
verbatim to the private archive via :class:`wdp.archive.store.ArchiveStore` under
``{match_id}/bbc/{timestamp}.html`` before anything reads it. Public citations
drawn from that raw later are <25-word excerpts (E4 / SPEC §11); the full page
never leaves the private archive.

url_pattern (verified live 2026-07-17 against a real BBC live-text page):
    ``https://www.bbc.com/sport/football/live/{bbc_live_id}`` where
    ``{bbc_live_id}`` is a BBC cps asset id (e.g. ``c0qykky8x8wt``) for the
    match's live-text page. Resolved from ``rules/sources.yaml`` at fetch time.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "bbc"
EXT = "html"


class FetchResult(BaseModel):
    """Outcome of one fetch+archive pass (the ``url`` feeds a claim's ``url``)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool  # False => identical to the latest archived payload (idempotent)


class BbcFetcher:
    """Fetch + archive a BBC Sport live-text page.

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

    def resolve_url(self, bbc_live_id: str) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``bbc_live_id``."""
        return resolve_url(SOURCE_ID, self._sources_path, bbc_live_id=bbc_live_id)

    def fetch(self, match_id: str, bbc_live_id: str) -> FetchResult:
        """GET the live-text page and archive the raw HTML bytes."""
        url = self.resolve_url(bbc_live_id)
        response = self._fetcher.get(url)
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)
        return FetchResult(
            match_id=match_id, url=url, archive_path=str(path), written=written
        )
