"""Guardian MBM fetcher: routes through Fetcher + ArchiveStore, archives raw HTML.

Deterministic, offline: httpx is mocked (MockTransport). Real network calls live
in the S3 live URL-verification spike, never in the suite.
"""

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.guardian import GuardianFetcher
from wdp.archive.store import ArchiveStore

MATCH_ID = "fd537388"
GUARDIAN_PATH = "2026/jul/15/england-v-argentina-world-cup-2026-semi-final-live"
MBM_HTML = b"<html><body><div class='block'>63 min: VAR overturns, penalty given.</div></body></html>"


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def test_fetch_goes_through_fetcher_and_archives_html(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["ua"] = request.headers.get("User-Agent")
        return httpx.Response(200, content=MBM_HTML)

    store = ArchiveStore(root=tmp_path)
    result = GuardianFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, GUARDIAN_PATH
    )

    assert seen["url"] == f"https://www.theguardian.com/football/live/{GUARDIAN_PATH}"
    assert seen["ua"].startswith("WhistleDataProject/")
    assert result.url == seen["url"]
    assert result.source_id == "guardian"
    assert result.written is True

    archived = list((tmp_path / MATCH_ID / "guardian").glob("*.html"))
    assert len(archived) == 1
    assert archived[0].read_bytes() == MBM_HTML
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_second_identical_fetch_is_idempotent(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=MBM_HTML)

    fetcher = GuardianFetcher(
        store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler)
    )
    first = fetcher.fetch(MATCH_ID, GUARDIAN_PATH)
    second = fetcher.fetch(MATCH_ID, GUARDIAN_PATH)

    assert first.written is True
    assert second.written is False
    assert len(list((tmp_path / MATCH_ID / "guardian").glob("*.html"))) == 1


def test_resolve_url_uses_registry_pattern(tmp_path):
    fetcher = GuardianFetcher(store=ArchiveStore(root=tmp_path))
    assert (
        fetcher.resolve_url("2026/jul/18/final-live")
        == "https://www.theguardian.com/football/live/2026/jul/18/final-live"
    )
