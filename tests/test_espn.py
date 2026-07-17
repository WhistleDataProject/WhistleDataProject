"""ESPN commentary-JSON fetcher: routes through Fetcher + ArchiveStore, archives raw JSON.

Deterministic, offline: httpx is mocked (MockTransport). The live endpoint
verification (fifa.world slug, event 760515) lives in the S3 spike, never here.
"""

import json

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.espn import EspnFetcher
from wdp.archive.store import ArchiveStore

MATCH_ID = "fd537388"
ESPN_EVENT_ID = 760515
SUMMARY_JSON = {
    "commentary": [
        {"time": {"displayValue": "63'"}, "text": "VAR check for a possible penalty."}
    ],
    "keyEvents": [{"type": {"text": "Penalty - Scored"}}],
}


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def test_fetch_goes_through_fetcher_and_archives_json(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["ua"] = request.headers.get("User-Agent")
        return httpx.Response(200, json=SUMMARY_JSON)

    store = ArchiveStore(root=tmp_path)
    result = EspnFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, ESPN_EVENT_ID
    )

    # Public JSON endpoint (no key), routed through the identified Fetcher.
    assert seen["url"] == (
        "https://site.api.espn.com/apis/site/v2/sports/soccer/"
        f"fifa.world/summary?event={ESPN_EVENT_ID}"
    )
    assert seen["ua"].startswith("WhistleDataProject/")
    assert result.url == seen["url"]
    assert result.source_id == "espn"
    assert result.written is True

    # Raw JSON archived under fd{id}/espn with a .json ext + sha256 sidecar.
    archived = list((tmp_path / MATCH_ID / "espn").glob("*.json"))
    assert len(archived) == 1
    assert json.loads(archived[0].read_text())["commentary"][0]["text"].startswith("VAR")
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_second_identical_fetch_is_idempotent(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=SUMMARY_JSON)

    fetcher = EspnFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler))
    first = fetcher.fetch(MATCH_ID, ESPN_EVENT_ID)
    second = fetcher.fetch(MATCH_ID, ESPN_EVENT_ID)

    assert first.written is True
    assert second.written is False
    assert len(list((tmp_path / MATCH_ID / "espn").glob("*.json"))) == 1


def test_resolve_url_uses_registry_pattern(tmp_path):
    fetcher = EspnFetcher(store=ArchiveStore(root=tmp_path))
    assert fetcher.resolve_url("999").endswith("/fifa.world/summary?event=999")
