"""Wikipedia match-page fetcher (SPEC §4 wikipedia ingestion).

wikipedia (Wikimedia, base_trust 3, ``rules/sources.yaml``) is a fast *tertiary*
VAR attester (SPEC §4 / §11): crowd-sourced, tier-3 max, and cannot complete a
Tier A quorum alone (E7). Content is CC BY-SA. This module is FETCH + ARCHIVE
only — parsing the match-report section into claims is a later milestone (SPEC §4)
and runs against the archived raw, never the live page (re-parseability).

Every GET is routed through the rate-limited :class:`wdp.archive.base.Fetcher`
(1 req/sec/domain, identified UA, no 403 retry — SPEC §4). The raw article HTML is
stored verbatim to the private archive via :class:`wdp.archive.store.ArchiveStore`
under ``{match_id}/wikipedia/{timestamp}.html`` (with the store's ``.sha256``
sidecar) before anything reads it.

url_pattern (VERIFIED 2026-07-17): ``https://en.wikipedia.org/wiki/{page_title}``
returned 200 for a real article. ``{page_title}`` is the article title with
underscores (e.g. ``2026_FIFA_World_Cup_final``); the per-match title is not
derivable from the football-data.org spine, so it must be supplied via the spine
``source_ids`` block (see ``rules/sources.yaml``). Resolved from the registry at
fetch time.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "wikipedia"
EXT = "html"


class FetchResult(BaseModel):
    """Outcome of one fetch+archive pass (the ``url`` feeds a claim's ``url``)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool  # False => identical to the latest archived payload (idempotent)


class WikipediaFetcher:
    """Fetch + archive a Wikipedia match/tournament page.

    Fetch-only: the raw HTML is archived under the canonical fdorg ``match_id``;
    parsing the match-report section is deferred and reads the archived bytes.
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

    def resolve_url(self, page_title: str) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``page_title``."""
        return resolve_url(SOURCE_ID, self._sources_path, page_title=page_title)

    def fetch(self, match_id: str, page_title: str) -> FetchResult:
        """GET the article page and archive the raw HTML bytes."""
        url = self.resolve_url(page_title)
        response = self._fetcher.get(url)
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)
        return FetchResult(
            match_id=match_id, url=url, archive_path=str(path), written=written
        )
