"""BBC live-text fetcher: routes through Fetcher + ArchiveStore, archives raw HTML.

Deterministic, offline: httpx is mocked (MockTransport). Real network calls live
in the S3 live URL-verification spike, never in the suite.
"""

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.bbc import BbcFetcher
from wdp.archive.store import ArchiveStore

MATCH_ID = "fd537388"
BBC_LIVE_ID = "c0qykky8x8wt"
LIVE_HTML = b"<html><body><li>63 min: VAR check for a possible penalty ...</li></body></html>"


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
        return httpx.Response(200, content=LIVE_HTML)

    store = ArchiveStore(root=tmp_path)
    result = BbcFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, BBC_LIVE_ID
    )

    # GET routed through the identified, rate-limited Fetcher (SPEC §4).
    assert seen["url"] == f"https://www.bbc.com/sport/football/live/{BBC_LIVE_ID}"
    assert seen["ua"].startswith("WhistleDataProject/")
    # url_pattern resolution matches rules/sources.yaml.
    assert result.url == seen["url"]
    assert result.source_id == "bbc"
    assert result.written is True

    # Raw HTML archived under fd{id}/bbc with a .html ext + sha256 sidecar.
    archived = list((tmp_path / MATCH_ID / "bbc").glob("*.html"))
    assert len(archived) == 1
    assert archived[0].read_bytes() == LIVE_HTML
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_second_identical_fetch_is_idempotent(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=LIVE_HTML)

    fetcher = BbcFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler))
    first = fetcher.fetch(MATCH_ID, BBC_LIVE_ID)
    second = fetcher.fetch(MATCH_ID, BBC_LIVE_ID)

    assert first.written is True
    assert second.written is False  # identical payload not re-written (M0 idempotency)
    assert len(list((tmp_path / MATCH_ID / "bbc").glob("*.html"))) == 1


def test_resolve_url_uses_registry_pattern(tmp_path):
    fetcher = BbcFetcher(store=ArchiveStore(root=tmp_path))
    assert (
        fetcher.resolve_url("cabc123")
        == "https://www.bbc.com/sport/football/live/cabc123"
    )
