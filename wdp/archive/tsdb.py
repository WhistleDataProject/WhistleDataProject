"""TheSportsDB timeline fetcher (SPEC §4 tsdb ingestion).

tsdb (TheSportsDB, base_trust 3, ``rules/sources.yaml``) is a *supplementary*
attester only (SPEC §4): crowd-sourced, tier-3 max, never quorum-completing.
This module is FETCH + ARCHIVE only — parsing the timeline into claims is a later
milestone and runs against the archived raw JSON, never a live call
(re-parseability, SPEC §4).

Auth: the free API key from env ``WDP_TSDB_KEY`` (SPEC §9); the public developer
key ``"123"`` is the default when unset. Every GET is routed through the
rate-limited :class:`wdp.archive.base.Fetcher` (1 req/sec/domain, identified UA,
no 403 retry — SPEC §4) and the raw JSON is stored verbatim to the private archive
via :class:`wdp.archive.store.ArchiveStore` under ``{match_id}/tsdb/{timestamp}.json``
(with the store's ``.sha256`` sidecar).

url_pattern (VERIFIED 2026-07-17): ``.../api/v1/json/{tsdb_key}/lookuptimeline.php``
``?id={tsdb_event_id}`` returned valid JSON (200) with key ``123``. ``{tsdb_event_id}``
is a TheSportsDB event id, not derivable from the football-data.org spine, so it
must be supplied via the spine ``source_ids`` block (see ``rules/sources.yaml``).
The ``{tsdb_key}`` placeholder is filled from ``WDP_TSDB_KEY`` at fetch time.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "tsdb"
EXT = "json"
#: Public developer key when ``WDP_TSDB_KEY`` is unset (TheSportsDB free tier).
DEFAULT_KEY = "123"


class FetchResult(BaseModel):
    """Outcome of one fetch+archive pass (the ``url`` feeds a claim's ``url``)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool  # False => identical to the latest archived payload (idempotent)


class TsdbFetcher:
    """Fetch + archive a TheSportsDB event timeline.

    Fetch-only: the raw JSON is archived under the canonical fdorg ``match_id``;
    parsing is deferred and reads the archived bytes.
    """

    def __init__(
        self,
        store: ArchiveStore,
        fetcher: Fetcher | None = None,
        key: str | None = None,
        sources_path: str | Path | None = None,
    ):
        self._store = store
        self._fetcher = fetcher or Fetcher()
        self._key = key or os.environ.get("WDP_TSDB_KEY") or DEFAULT_KEY
        self._sources_path = sources_path

    def resolve_url(self, tsdb_event_id: str | int) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``tsdb_event_id``."""
        return resolve_url(
            SOURCE_ID,
            self._sources_path,
            tsdb_key=self._key,
            tsdb_event_id=tsdb_event_id,
        )

    def fetch(self, match_id: str, tsdb_event_id: str | int) -> FetchResult:
        """GET the timeline endpoint and archive the raw JSON bytes."""
        url = self.resolve_url(tsdb_event_id)
        response = self._fetcher.get(url)
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)
        return FetchResult(
            match_id=match_id, url=url, archive_path=str(path), written=written
        )
