"""fdorg spine fetcher: routes through Fetcher + ArchiveStore, normalizes spine.

Deterministic, offline: httpx is mocked (MockTransport). Real network calls live
in the E6 spike (wdp/archive/E6_FINDING.md), never in the suite.
"""

import json

import httpx
import pytest

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.fdorg import (
    FdorgFetcher,
    build_spine,
    match_id_for,
)
from wdp.archive.store import ArchiveStore

# Real free-tier shape (referees present, lineups empty) + a paid-shape lineup.
FREE_TIER_MATCH = {
    "id": 537388,
    "utcDate": "2026-07-15T19:00:00Z",
    "status": "FINISHED",
    "stage": "SEMI_FINALS",
    "matchday": None,
    "group": None,
    "venue": None,
    "competition": {"code": "WC", "name": "FIFA World Cup"},
    "season": {"id": 2398},
    "homeTeam": {"id": 770, "name": "England", "shortName": "England", "tla": "ENG"},
    "awayTeam": {"id": 762, "name": "Argentina", "shortName": "Argentina", "tla": "ARG"},
    "score": {"winner": "AWAY_TEAM", "fullTime": {"home": 1, "away": 2}},
    "referees": [
        {"id": 76608, "name": "Ismail Elfath", "type": "REFEREE", "nationality": "United States"}
    ],
}

PAID_TIER_MATCH = {
    "id": 537388,
    "status": "FINISHED",
    "competition": {"code": "WC", "name": "FIFA World Cup"},
    "season": {"id": 2398},
    "homeTeam": {
        "id": 770,
        "name": "England",
        "formation": "4-3-3",
        "coach": {"name": "T. Tuchel"},
        "lineup": [
            {"id": 1, "name": "J. Pickford", "position": "Goalkeeper", "shirtNumber": 1},
            {"id": 2, "name": "H. Kane", "position": "Offence", "shirtNumber": 9},
        ],
        "bench": [{"id": 3, "name": "P. Foden", "position": "Offence", "shirtNumber": 11}],
    },
    "awayTeam": {"id": 762, "name": "Argentina", "lineup": [], "bench": []},
    "referees": [
        {"id": 76608, "name": "Ismail Elfath", "type": "REFEREE"},
        {"id": 2, "name": "A. Assistant", "type": "ASSISTANT_REFEREE_N1"},
        {"id": 3, "name": "V. Var", "type": "VIDEO_ASSISTANT_REFEREE_N1"},
    ],
}


def _fetcher_for(handler) -> Fetcher:
    # Mirror the real Fetcher's default client (identified UA, SPEC §4).
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    # min_interval=0 so the suite never actually sleeps.
    limiter = RateLimiter(min_interval=0.0)
    return Fetcher(limiter=limiter, client=client)


def test_match_id_format():
    assert match_id_for(537388) == "fd537388"
    assert match_id_for("419841") == "fd419841"


def test_build_spine_free_tier_referee_no_lineups():
    spine = build_spine(FREE_TIER_MATCH, fetched_at="2026-07-17T00:00:00Z")
    assert spine.match_id == "fd537388"
    assert spine.competition_code == "WC"
    assert spine.status == "FINISHED"
    assert [(r.name, r.role) for r in spine.referees] == [("Ismail Elfath", "main")]
    assert spine.home_team.name == "England"
    assert spine.lineups_available is False
    assert spine.home_team.lineup == []


def test_build_spine_paid_tier_lineups_and_crew_roles():
    spine = build_spine(PAID_TIER_MATCH)
    assert spine.lineups_available is True
    assert spine.home_team.formation == "4-3-3"
    assert spine.home_team.coach == "T. Tuchel"
    names = [p.name for p in spine.home_team.lineup]
    assert names == ["J. Pickford", "H. Kane"]
    roles = {r.role for r in spine.referees}
    assert roles == {"main", "ar1", "var"}


def test_fetch_match_sends_auth_header_and_archives(tmp_path):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["token"] = request.headers.get("X-Auth-Token")
        seen["ua"] = request.headers.get("User-Agent")
        return httpx.Response(200, json=FREE_TIER_MATCH)

    store = ArchiveStore(root=tmp_path)
    fetcher = FdorgFetcher(
        store=store,
        fetcher=_fetcher_for(handler),
        token="secret-token",
        spine_dir=tmp_path / "spine",
    )
    data = fetcher.fetch_match(537388)

    assert data["id"] == 537388
    assert seen["url"] == "https://api.football-data.org/v4/matches/537388"
    assert seen["token"] == "secret-token"
    assert seen["ua"].startswith("WhistleDataProject/")  # identified UA, SPEC §4
    # Raw payload archived under fd{id}/fdorg with a sha256 sidecar.
    archived = list((tmp_path / "fd537388" / "fdorg").glob("*.json"))
    assert len(archived) == 1
    assert json.loads(archived[0].read_text())["id"] == 537388
    assert archived[0].with_name(archived[0].name + ".sha256").is_file()


def test_fetch_spine_writes_normalized_json(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=FREE_TIER_MATCH)

    store = ArchiveStore(root=tmp_path)
    spine_dir = tmp_path / "spine"
    fetcher = FdorgFetcher(
        store=store,
        fetcher=_fetcher_for(handler),
        token="t",
        spine_dir=spine_dir,
    )
    spine, path = fetcher.fetch_spine(537388)

    assert path == spine_dir / "fd537388.json"
    written = json.loads(path.read_text())
    assert written["match_id"] == "fd537388"
    assert written["referees"][0]["name"] == "Ismail Elfath"
    assert written["lineups_available"] is False


def test_list_competition_matches(tmp_path):
    payload = {"matches": [{"id": 537388, "status": "FINISHED"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        assert "competitions/WC/matches" in str(request.url)
        assert "status=FINISHED" in str(request.url)
        return httpx.Response(200, json=payload)

    fetcher = FdorgFetcher(
        store=ArchiveStore(root=tmp_path),
        fetcher=_fetcher_for(handler),
        token="t",
        spine_dir=tmp_path / "spine",
    )
    matches = fetcher.list_competition_matches("WC", status="FINISHED")
    assert matches == payload["matches"]


def test_missing_token_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("FOOTBALL_DATA_TOKEN", raising=False)
    with pytest.raises(ValueError, match="FOOTBALL_DATA_TOKEN"):
        FdorgFetcher(store=ArchiveStore(root=tmp_path))
