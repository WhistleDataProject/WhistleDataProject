"""football-data.org spine fetcher (SPEC §2 identifiers, §4 fdorg ingestion).

fdorg is the *spine* source (base_trust 1, rules/sources.yaml): it assigns the
canonical ``match_id`` (``fd{football-data.org id}``, SPEC §2) and supplies the
fixture, result, referee crew, and — on paid tiers — lineups.

All HTTP GETs are routed through the rate-limited :class:`wdp.archive.base.Fetcher`
(1 req/sec/domain, identified UA, no 403 retries — SPEC §4) and every raw JSON
payload is written to the private archive via :class:`wdp.archive.store.ArchiveStore`
before it is parsed. Parsers run against archived raw, never live pages
(re-parseability, SPEC §4). The normalized spine is emitted to
``data/spine/{match_id}.json`` (SPEC §1 layout).

Auth: ``X-Auth-Token`` header, value from env ``FOOTBALL_DATA_TOKEN`` (SPEC §9).

E6 finding (substitution / lineup timing — see wdp/archive/E6_FINDING.md):
    The football-data.org FREE tier does NOT expose lineups, goals, bookings, or
    substitutions on ``GET /v4/matches/{id}``: those keys come back ``null`` /
    empty. Only the fixture framing, score, and referee crew are populated (and
    the free crew is the main ``REFEREE`` alone). Therefore fdorg is insufficient
    for sub-minute lineup/substitution timing and the apifootball fallback
    (wdp/archive/apifootball.py) is required for that data. Verified live against
    real WC-2026 matches on 2026-07-17.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from wdp.archive.base import Fetcher
from wdp.archive.store import ArchiveStore

SOURCE_ID = "fdorg"
API_BASE = "https://api.football-data.org/v4"
#: rules/sources.yaml url_pattern for fdorg.
MATCH_URL_PATTERN = API_BASE + "/matches/{fd_match_id}"
COMPETITION_MATCHES_URL_PATTERN = API_BASE + "/competitions/{code}/matches"

#: football-data.org referee ``type`` -> SPEC §3.3 ``referee role`` vocabulary.
_REFEREE_ROLE_BY_TYPE = {
    "REFEREE": "main",
    "ASSISTANT_REFEREE_N1": "ar1",
    "ASSISTANT_REFEREE_N2": "ar2",
    "FOURTH_OFFICIAL": "fourth",
    "VIDEO_ASSISTANT_REFEREE_N1": "var",
    "VIDEO_ASSISTANT_REFEREE_N2": "avar",
}


def match_id_for(fd_match_id: int | str) -> str:
    """Canonical ``match_id`` for a football-data.org id (SPEC §2)."""
    return f"fd{fd_match_id}"


# --- normalized spine schema (committed JSON, data/spine/{match_id}.json) ------


class SpinePlayer(BaseModel):
    fd_id: int | None = None
    name: str
    position: str | None = None
    shirt_number: int | None = None


class SpineTeam(BaseModel):
    fd_id: int | None = None
    name: str | None = None
    short_name: str | None = None
    tla: str | None = None
    coach: str | None = None
    formation: str | None = None
    lineup: list[SpinePlayer] = Field(default_factory=list)
    bench: list[SpinePlayer] = Field(default_factory=list)


class SpineReferee(BaseModel):
    fd_id: int | None = None
    name: str
    role: str  # SPEC §3.3: main|var|avar|ar1|ar2|fourth (or raw type, lowercased)
    nationality: str | None = None


class Spine(BaseModel):
    """Normalized structured spine for one match (fdorg-sourced)."""

    match_id: str
    source_id: str = SOURCE_ID
    fetched_at: str
    fd_match_id: int
    competition_code: str | None = None
    competition_name: str | None = None
    season: int | None = None
    utc_date: str | None = None
    status: str | None = None
    stage: str | None = None
    matchday: int | None = None
    group: str | None = None
    venue: str | None = None
    home_team: SpineTeam
    away_team: SpineTeam
    score: dict | None = None
    referees: list[SpineReferee] = Field(default_factory=list)
    #: True when fdorg returned no lineups (free-tier / pre-match): apifootball
    #: is the E6 fallback for lineups + substitution minutes.
    lineups_available: bool = False


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_players(raw_players: list[dict] | None) -> list[SpinePlayer]:
    return [
        SpinePlayer(
            fd_id=p.get("id"),
            name=p.get("name") or "",
            position=p.get("position"),
            shirt_number=p.get("shirtNumber"),
        )
        for p in (raw_players or [])
        if p.get("name")
    ]


def _normalize_team(raw_team: dict) -> SpineTeam:
    coach = (raw_team.get("coach") or {}).get("name")
    return SpineTeam(
        fd_id=raw_team.get("id"),
        name=raw_team.get("name"),
        short_name=raw_team.get("shortName"),
        tla=raw_team.get("tla"),
        coach=coach,
        formation=raw_team.get("formation"),
        lineup=_normalize_players(raw_team.get("lineup")),
        bench=_normalize_players(raw_team.get("bench")),
    )


def _normalize_referees(raw_referees: list[dict] | None) -> list[SpineReferee]:
    out: list[SpineReferee] = []
    for r in raw_referees or []:
        if not r.get("name"):
            continue
        rtype = r.get("type") or ""
        role = _REFEREE_ROLE_BY_TYPE.get(rtype, rtype.lower() or "unknown")
        out.append(
            SpineReferee(
                fd_id=r.get("id"),
                name=r["name"],
                role=role,
                nationality=r.get("nationality"),
            )
        )
    return out


def build_spine(raw_match: dict, fetched_at: str | None = None) -> Spine:
    """Normalize a ``/v4/matches/{id}`` payload into a :class:`Spine`.

    Pure function over the archived raw JSON (re-parseability, SPEC §4).
    """
    home = _normalize_team(raw_match.get("homeTeam") or {})
    away = _normalize_team(raw_match.get("awayTeam") or {})
    competition = raw_match.get("competition") or {}
    season = raw_match.get("season") or {}
    referees = _normalize_referees(raw_match.get("referees"))
    lineups_available = bool(home.lineup or away.lineup)
    return Spine(
        match_id=match_id_for(raw_match["id"]),
        fetched_at=fetched_at or _utcnow_iso(),
        fd_match_id=raw_match["id"],
        competition_code=competition.get("code"),
        competition_name=competition.get("name"),
        season=season.get("id"),
        utc_date=raw_match.get("utcDate"),
        status=raw_match.get("status"),
        stage=raw_match.get("stage"),
        matchday=raw_match.get("matchday"),
        group=raw_match.get("group"),
        venue=raw_match.get("venue"),
        home_team=home,
        away_team=away,
        score=raw_match.get("score"),
        referees=referees,
        lineups_available=lineups_available,
    )


class FdorgFetcher:
    """Fetch + archive + normalize football-data.org spine data.

    Every GET goes through the shared rate-limited :class:`Fetcher`; every raw
    payload is persisted with :class:`ArchiveStore` before normalization.
    """

    def __init__(
        self,
        store: ArchiveStore,
        fetcher: Fetcher | None = None,
        token: str | None = None,
        spine_dir: str | Path = Path("data/spine"),
    ):
        token = token or os.environ.get("FOOTBALL_DATA_TOKEN")
        if not token:
            raise ValueError("FOOTBALL_DATA_TOKEN not set (SPEC §9)")
        self._store = store
        self._fetcher = fetcher or Fetcher()
        self._headers = {"X-Auth-Token": token}
        self._spine_dir = Path(spine_dir)

    def _get_json(self, url: str) -> tuple[dict, bytes]:
        response: httpx.Response = self._fetcher.get(url, headers=self._headers)
        return response.json(), response.content

    def list_competition_matches(self, code: str = "WC", status: str | None = None) -> list[dict]:
        """Return the match list for a competition (e.g. ``WC``), optionally filtered.

        Not archived (a discovery index, not per-match raw): used to resolve a
        concrete match id before fetching + archiving the match itself.
        """
        url = COMPETITION_MATCHES_URL_PATTERN.format(code=quote(code))
        if status:
            url += f"?status={quote(status)}"
        data, _ = self._get_json(url)
        return data.get("matches", [])

    def fetch_match(self, fd_match_id: int | str) -> dict:
        """GET one match and archive the raw JSON; returns the parsed payload."""
        url = MATCH_URL_PATTERN.format(fd_match_id=quote(str(fd_match_id)))
        data, raw = self._get_json(url)
        self._store.save(match_id_for(fd_match_id), SOURCE_ID, raw, "json")
        return data

    def fetch_spine(self, fd_match_id: int | str) -> tuple[Spine, Path]:
        """Fetch + archive a match, then write ``data/spine/{match_id}.json``.

        Returns the :class:`Spine` and the path written.
        """
        raw_match = self.fetch_match(fd_match_id)
        spine = build_spine(raw_match)
        path = self.write_spine(spine)
        return spine, path

    def write_spine(self, spine: Spine) -> Path:
        self._spine_dir.mkdir(parents=True, exist_ok=True)
        path = self._spine_dir / f"{spine.match_id}.json"
        path.write_text(json.dumps(spine.model_dump(), indent=2, sort_keys=False) + "\n")
        return path
