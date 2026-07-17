"""apifootball cross-check / E6 fallback: Fetcher + ArchiveStore, sub-minute parse.

Deterministic, offline: httpx is mocked. Fixtures mirror the real API-Football
shape confirmed live during the E6 spike (see wdp/archive/E6_FINDING.md).
"""

import json

import httpx
import pytest

from wdp.archive.apifootball import (
    ApiFootballFetcher,
    extract_lineups,
    extract_substitutions,
)
from wdp.archive.base import Fetcher, RateLimiter
from wdp.archive.store import ArchiveStore

LINEUPS_RESPONSE = {
    "response": [
        {
            "team": {"id": 768, "name": "England"},
            "formation": "4-3-3",
            "coach": {"id": 1, "name": "T. Tuchel"},
            "startXI": [
                {"player": {"id": 1, "name": "J. Pickford", "number": 1, "pos": "G"}},
                {"player": {"id": 2, "name": "H. Kane", "number": 9, "pos": "F"}},
            ],
            "substitutes": [
                {"player": {"id": 3, "name": "P. Foden", "number": 11, "pos": "F"}}
            ],
        }
    ]
}

EVENTS_RESPONSE = {
    "response": [
        {"time": {"elapsed": 23, "extra": None}, "type": "Goal",
         "team": {"name": "England"}, "player": {"name": "H. Kane"}},
        {"time": {"elapsed": 46, "extra": None}, "type": "subst",
         "team": {"name": "Argentina"}, "player": {"name": "A. In"}, "assist": {"name": "B. Out"}},
        {"time": {"elapsed": 90, "extra": 3}, "type": "subst",
         "team": {"name": "England"}, "player": {"name": "C. In"}, "assist": {"name": "D. Out"}},
    ]
}


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def test_extract_lineups():
    teams = extract_lineups(LINEUPS_RESPONSE["response"])
    assert len(teams) == 1
    t = teams[0]
    assert t.name == "England"
    assert t.formation == "4-3-3"
    assert t.coach == "T. Tuchel"
    assert [p.name for p in t.start_xi] == ["J. Pickford", "H. Kane"]
    assert [p.name for p in t.bench] == ["P. Foden"]


def test_extract_substitutions_minutes():
    subs = extract_substitutions(EVENTS_RESPONSE["response"])
    # Only the two subst events, goal ignored.
    assert len(subs) == 2
    assert subs[0].minute == 46
    assert subs[0].player_in == "A. In"
    assert subs[0].player_out == "B. Out"
    assert subs[1].minute == 90
    assert subs[1].added == 3


def test_fetch_lineups_sends_key_and_archives(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-apisports-key")
        return httpx.Response(200, json=LINEUPS_RESPONSE)

    store = ArchiveStore(root=tmp_path)
    fetcher = ApiFootballFetcher(
        store=store, fetcher=_fetcher_for(handler), key="secret-key"
    )
    teams = fetcher.fetch_lineups("fd537388", 979138)

    assert teams[0].name == "England"
    assert seen["key"] == "secret-key"
    assert "fixtures/lineups" in seen["url"]
    assert "fixture=979138" in seen["url"]
    archived = list((tmp_path / "fd537388" / "apifootball_lineups").glob("*.json"))
    assert len(archived) == 1
    assert json.loads(archived[0].read_text())["response"][0]["team"]["name"] == "England"


def test_fetch_substitutions_archives_events(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=EVENTS_RESPONSE)

    store = ArchiveStore(root=tmp_path)
    fetcher = ApiFootballFetcher(
        store=store, fetcher=_fetcher_for(handler), key="k"
    )
    subs = fetcher.fetch_substitutions("fd537388", 979138)
    assert [s.minute for s in subs] == [46, 90]
    archived = list((tmp_path / "fd537388" / "apifootball_events").glob("*.json"))
    assert len(archived) == 1


def test_missing_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("API_FOOTBALL_KEY", raising=False)
    with pytest.raises(ValueError, match="API_FOOTBALL_KEY"):
        ApiFootballFetcher(store=ArchiveStore(root=tmp_path))
