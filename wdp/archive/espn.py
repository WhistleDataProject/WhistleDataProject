"""ESPN commentary-JSON fetcher (SPEC §4 espn ingestion).

espn (ESPN, base_trust 2, ``rules/sources.yaml``) is the structured *third* VAR
attester (SPEC §4): its public ``site.api.espn.com`` summary endpoint returns
Opta-fed commentary with clock + type fields. Because it is Opta-fed, its
upstream correlation with other Opta consumers is noted for independent-chain
counting (E7). This module is FETCH + ARCHIVE only — parsing the ``commentary`` /
``keyEvents`` arrays into claims is milestone M2 and runs against the archived raw
JSON, never a live call (re-parseability, SPEC §4).

Public endpoint, no API key. Every GET is routed through the rate-limited
:class:`wdp.archive.base.Fetcher` (1 req/sec/domain, identified UA, no 403 retry —
SPEC §4) and the raw JSON is stored verbatim to the private archive via
:class:`wdp.archive.store.ArchiveStore` under ``{match_id}/espn/{timestamp}.json``.

url_pattern (verified live 2026-07-17): the ``fifa.world`` league slug is correct
for WC 2026 (ESPN league id 606, season 2026). The summary endpoint
``.../soccer/fifa.world/summary?event={espn_event_id}`` returned 116 commentary
entries + 41 keyEvents for the England–Argentina semi-final (event 760515).
Resolved from ``rules/sources.yaml`` at fetch time.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "espn"
EXT = "json"


class FetchResult(BaseModel):
    """Outcome of one fetch+archive pass (the ``url`` feeds a claim's ``url``)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool  # False => identical to the latest archived payload (idempotent)


class EspnFetcher:
    """Fetch + archive an ESPN match-summary commentary JSON payload.

    Fetch-only: the raw JSON bytes are archived under the canonical fdorg
    ``match_id``; parsing is deferred to M2 and reads the archived bytes.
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

    def resolve_url(self, espn_event_id: str | int) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``espn_event_id``."""
        return resolve_url(SOURCE_ID, self._sources_path, espn_event_id=espn_event_id)

    def fetch(self, match_id: str, espn_event_id: str | int) -> FetchResult:
        """GET the summary endpoint and archive the raw JSON bytes."""
        url = self.resolve_url(espn_event_id)
        response = self._fetcher.get(url)
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)
        return FetchResult(
            match_id=match_id, url=url, archive_path=str(path), written=written
        )
