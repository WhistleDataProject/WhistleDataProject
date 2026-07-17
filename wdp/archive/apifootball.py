"""API-Football cross-check + E6 fallback fetcher (SPEC §4 apifootball).

apifootball (API-Sports, base_trust 1, rules/sources.yaml) is a spine *cross-check*
and, crucially, the E6 fallback for substitution-minute and lineup data that the
football-data.org free tier does not expose (see wdp/archive/fdorg.py and
wdp/archive/E6_FINDING.md).

Like fdorg, every GET is routed through the rate-limited
:class:`wdp.archive.base.Fetcher` (SPEC §4 politeness) and every raw payload is
written to the private archive via :class:`wdp.archive.store.ArchiveStore` before
parsing. Data is keyed under the canonical fdorg ``match_id`` so cross-source raw
lands beside the spine in the archive tree (SPEC §1).

Auth: ``x-apisports-key`` header, value from env ``API_FOOTBALL_KEY`` (SPEC §9).

E6 caveat (verified live 2026-07-17): the API-Football *Free* plan only covers
seasons 2022-2024, so it cannot reach WC-2026 fixtures directly — its lineup +
substitution-minute shape was confirmed against a real 2022 World Cup fixture.
The endpoints and normalization below are correct for any accessible season; the
2026 tournament needs a paid plan (or an alternate sub-minute source).
"""

from __future__ import annotations

import os
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field

from wdp.archive.base import Fetcher
from wdp.archive.store import ArchiveStore

SOURCE_ID = "apifootball"
API_BASE = "https://v3.football.api-sports.io"
#: rules/sources.yaml url_pattern for apifootball.
FIXTURE_URL_PATTERN = API_BASE + "/fixtures?id={af_fixture_id}"


# --- normalized cross-check shapes --------------------------------------------


class Substitution(BaseModel):
    """One substitution with its minute (the E6 target datum)."""

    minute: int | None = None
    added: int | None = None  # stoppage-time offset (API-Football ``time.extra``)
    team: str | None = None
    player_in: str | None = None
    player_out: str | None = None


class LineupPlayer(BaseModel):
    af_id: int | None = None
    name: str
    number: int | None = None
    position: str | None = None


class TeamLineup(BaseModel):
    af_id: int | None = None
    name: str | None = None
    formation: str | None = None
    coach: str | None = None
    start_xi: list[LineupPlayer] = Field(default_factory=list)
    bench: list[LineupPlayer] = Field(default_factory=list)


def _players(entries: list[dict] | None) -> list[LineupPlayer]:
    out: list[LineupPlayer] = []
    for e in entries or []:
        p = e.get("player") or {}
        if not p.get("name"):
            continue
        out.append(
            LineupPlayer(
                af_id=p.get("id"),
                name=p["name"],
                number=p.get("number"),
                position=p.get("pos"),
            )
        )
    return out


def extract_lineups(lineups_response: list[dict]) -> list[TeamLineup]:
    """Normalize a ``/fixtures/lineups`` ``response`` array into team lineups."""
    teams: list[TeamLineup] = []
    for t in lineups_response or []:
        team = t.get("team") or {}
        coach = (t.get("coach") or {}).get("name")
        teams.append(
            TeamLineup(
                af_id=team.get("id"),
                name=team.get("name"),
                formation=t.get("formation"),
                coach=coach,
                start_xi=_players(t.get("startXI")),
                bench=_players(t.get("substitutes")),
            )
        )
    return teams


def extract_substitutions(events_response: list[dict]) -> list[Substitution]:
    """Pull substitution events (with minute) from a ``/fixtures/events`` response.

    This is the E6 fallback: sub-minute timing football-data.org's free tier omits.
    API-Football encodes a substitution as ``type == "subst"`` where ``player`` is
    the incoming player and ``assist`` is the outgoing player.
    """
    subs: list[Substitution] = []
    for e in events_response or []:
        if (e.get("type") or "").lower() != "subst":
            continue
        time = e.get("time") or {}
        subs.append(
            Substitution(
                minute=time.get("elapsed"),
                added=time.get("extra"),
                team=(e.get("team") or {}).get("name"),
                player_in=(e.get("player") or {}).get("name"),
                player_out=(e.get("assist") or {}).get("name"),
            )
        )
    return subs


class ApiFootballFetcher:
    """Fetch + archive API-Football cross-check / fallback data.

    Raw payloads are archived under the canonical fdorg ``match_id`` so they sit
    alongside the spine; API-Football's own numeric fixture id is the request key.
    """

    def __init__(
        self,
        store: ArchiveStore,
        fetcher: Fetcher | None = None,
        key: str | None = None,
    ):
        key = key or os.environ.get("API_FOOTBALL_KEY")
        if not key:
            raise ValueError("API_FOOTBALL_KEY not set (SPEC §9)")
        self._store = store
        self._fetcher = fetcher or Fetcher()
        self._headers = {"x-apisports-key": key}

    def _get(self, path: str, params: dict) -> tuple[dict, bytes]:
        url = f"{API_BASE}/{path}?{urlencode(params)}"
        response: httpx.Response = self._fetcher.get(url, headers=self._headers)
        return response.json(), response.content

    def _archive(self, match_id: str, kind: str, raw: bytes) -> None:
        # kind (fixture/lineups/events) keeps the three payloads distinguishable
        # within the single apifootball source slot.
        self._store.save(match_id, f"{SOURCE_ID}_{kind}", raw, "json")

    def fetch_fixture(self, match_id: str, af_fixture_id: int | str) -> dict:
        """GET + archive fixture framing (cross-check against the fdorg spine)."""
        data, raw = self._get("fixtures", {"id": af_fixture_id})
        self._archive(match_id, "fixture", raw)
        return data

    def fetch_lineups(self, match_id: str, af_fixture_id: int | str) -> list[TeamLineup]:
        """GET + archive lineups; returns normalized team lineups (E6 fallback)."""
        data, raw = self._get("fixtures/lineups", {"fixture": af_fixture_id})
        self._archive(match_id, "lineups", raw)
        return extract_lineups(data.get("response", []))

    def fetch_substitutions(self, match_id: str, af_fixture_id: int | str) -> list[Substitution]:
        """GET + archive events; returns substitution minutes (E6 fallback)."""
        data, raw = self._get("fixtures/events", {"fixture": af_fixture_id})
        self._archive(match_id, "events", raw)
        return extract_substitutions(data.get("response", []))
