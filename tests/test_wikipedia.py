"""wikipedia fetcher: routes through Fetcher + ArchiveStore, archives raw HTML.

Deterministic, offline: httpx is mocked (MockTransport).
"""

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.store import ArchiveStore
from wdp.archive.wikipedia import WikipediaFetcher

MATCH_ID = "fd537388"
PAGE_TITLE = "2026_FIFA_World_Cup_final"
PAGE_HTML = b"<html><body><h2>Match</h2><p>VAR reviewed a penalty ...</p></body></html>"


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
        return httpx.Response(200, content=PAGE_HTML)

    store = ArchiveStore(root=tmp_path)
    result = WikipediaFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, PAGE_TITLE
    )

    assert seen["url"] == f"https://en.wikipedia.org/wiki/{PAGE_TITLE}"
    assert seen["ua"].startswith("WhistleDataProject/")
    assert result.url == seen["url"]
    assert result.source_id == "wikipedia"
    assert result.written is True

    archived = list((tmp_path / MATCH_ID / "wikipedia").glob("*.html"))
    assert len(archived) == 1
    assert archived[0].read_bytes() == PAGE_HTML
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_second_identical_fetch_is_idempotent(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=PAGE_HTML)

    fetcher = WikipediaFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler))
    first = fetcher.fetch(MATCH_ID, PAGE_TITLE)
    second = fetcher.fetch(MATCH_ID, PAGE_TITLE)

    assert first.written is True
    assert second.written is False
    assert len(list((tmp_path / MATCH_ID / "wikipedia").glob("*.html"))) == 1


def test_resolve_url_uses_registry_pattern(tmp_path):
    fetcher = WikipediaFetcher(store=ArchiveStore(root=tmp_path))
    assert (
        fetcher.resolve_url("Some_Match")
        == "https://en.wikipedia.org/wiki/Some_Match"
    )
