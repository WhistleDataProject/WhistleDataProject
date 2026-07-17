"""tsdb fetcher: routes through Fetcher + ArchiveStore, archives raw timeline JSON.

Deterministic, offline: httpx is mocked (MockTransport). The public dev key "123"
is the default; WDP_TSDB_KEY overrides it.
"""

import json

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.store import ArchiveStore
from wdp.archive.tsdb import TsdbFetcher

MATCH_ID = "fd537388"
TSDB_EVENT_ID = "2052704"
TIMELINE = {"timeline": [{"idTimeline": "1", "strTimeline": "Penalty"}]}


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def test_fetch_uses_default_dev_key_and_archives_json(tmp_path, monkeypatch):
    monkeypatch.delenv("WDP_TSDB_KEY", raising=False)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["ua"] = request.headers.get("User-Agent")
        return httpx.Response(200, json=TIMELINE)

    store = ArchiveStore(root=tmp_path)
    result = TsdbFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, TSDB_EVENT_ID
    )

    # public dev key "123" and lookuptimeline endpoint (SPEC §4)
    assert seen["url"] == (
        f"https://www.thesportsdb.com/api/v1/json/123/lookuptimeline.php?id={TSDB_EVENT_ID}"
    )
    assert seen["ua"].startswith("WhistleDataProject/")
    assert result.source_id == "tsdb"
    assert result.written is True

    archived = list((tmp_path / MATCH_ID / "tsdb").glob("*.json"))
    assert len(archived) == 1
    assert json.loads(archived[0].read_text())["timeline"][0]["idTimeline"] == "1"
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_env_key_overrides_default(tmp_path, monkeypatch):
    monkeypatch.setenv("WDP_TSDB_KEY", "SECRETKEY")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json=TIMELINE)

    TsdbFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, TSDB_EVENT_ID
    )
    assert "/json/SECRETKEY/lookuptimeline.php" in seen["url"]


def test_second_identical_fetch_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.delenv("WDP_TSDB_KEY", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=TIMELINE)

    fetcher = TsdbFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(handler))
    first = fetcher.fetch(MATCH_ID, TSDB_EVENT_ID)
    second = fetcher.fetch(MATCH_ID, TSDB_EVENT_ID)

    assert first.written is True
    assert second.written is False
    assert len(list((tmp_path / MATCH_ID / "tsdb").glob("*.json"))) == 1
