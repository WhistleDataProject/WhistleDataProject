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
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field

from wdp.archive.base import Fetcher
from wdp.archive.store import ArchiveStore
from wdp.entities import normalize_name

if TYPE_CHECKING:  # avoid a runtime archive-layer import cycle; duck-typed at runtime
    from wdp.archive.apifootball import Substitution, TeamLineup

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


class Minute(BaseModel):
    """SPEC §3.1 minute: period 1..5, running match minute, stoppage ``added``."""

    period: int = 1
    minute: int
    added: int = 0


class SpinePlayer(BaseModel):
    fd_id: int | None = None
    name: str
    position: str | None = None
    shirt_number: int | None = None
    #: Lineup/substitution timing (populated via the apifootball E6 fallback path,
    #: paywall-blocked for WC-2026 — see merge_apifootball_lineups + E6_FINDING.md).
    starter: bool | None = None
    on_minute: Minute | None = None  # minute this player came on (substitute in)
    off_minute: Minute | None = None  # minute this player went off (substitute out)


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
    #: Per-source press ids that are NOT derivable from the fdorg spine (espn event
    #: id, guardian dated slug, wikipedia page title, tsdb event id, bbc cps id).
    #: Populated by ``wdp resolve`` (wdp/archive/resolve.py); read by the archive
    #: fetchers (SPEC §2/§4). fdorg never mints these itself — a fresh spine fetch
    #: carries an empty block and ``write_spine`` preserves any resolved ids.
    source_ids: dict = Field(default_factory=dict)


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
        data = spine.model_dump()
        # A fresh fdorg fetch carries no source_ids (fdorg cannot derive press ids).
        # Preserve any `wdp resolve`-populated ids so a daily spine refresh does not
        # wipe them (they gate the press fetchers, SPEC §2/§4).
        if not data.get("source_ids") and path.is_file():
            try:
                prev_ids = (json.loads(path.read_text()) or {}).get("source_ids")
            except (json.JSONDecodeError, OSError):
                prev_ids = None
            if prev_ids:
                data["source_ids"] = prev_ids
        path.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")
        return path


# --- lineup / substitution-minute normalization (E6 fallback path) ------------
#
# The football-data.org FREE tier ships no lineups, and API-Football's free plan
# stops at season 2024, so genuinely populating WC-2026 lineups + sub minutes is
# PAYWALL-BLOCKED (see E6_FINDING.md, data/aliases.yaml header). The CODE path
# below is written + unit-tested against paid-tier / apifootball-2022-shaped
# payloads so it is ready the moment a paid plan is available. It does NOT invent
# 2026 lineups: with no apifootball input, spine lineups stay empty.


def minute_from_elapsed(elapsed: int, extra: int | None = None) -> Minute:
    """Map an API-Football ``time.elapsed`` (+ ``extra``) to a SPEC §3.1 Minute.

    API-Football keeps a running match minute (46-90 = 2nd half, 91-105/106-120 =
    extra time); we keep that running ``minute`` and derive ``period`` from it, per
    the SPEC §3.1 convention (e.g. 63' -> {period: 2, minute: 63}).
    """
    if elapsed <= 45:
        period = 1
    elif elapsed <= 90:
        period = 2
    elif elapsed <= 105:
        period = 3
    elif elapsed <= 120:
        period = 4
    else:
        period = 5
    return Minute(period=period, minute=elapsed, added=extra or 0)


def spine_players_from_apifootball(
    team_lineup: "TeamLineup", substitutions: list["Substitution"]
) -> tuple[list[SpinePlayer], list[SpinePlayer]]:
    """Normalize one apifootball TeamLineup (+ subs) into (start_xi, bench).

    Substitution minutes are matched to players by normalized name within the same
    team: a ``player_out`` stamps the starter's ``off_minute``; a ``player_in``
    stamps the bench player's ``on_minute``.
    """
    team_key = normalize_name(team_lineup.name or "")
    on_minute: dict[str, Minute] = {}
    off_minute: dict[str, Minute] = {}
    for s in substitutions:
        if s.team and normalize_name(s.team) != team_key:
            continue
        if s.minute is None:
            continue
        m = minute_from_elapsed(s.minute, s.added)
        if s.player_in:
            on_minute[normalize_name(s.player_in)] = m
        if s.player_out:
            off_minute[normalize_name(s.player_out)] = m

    start_xi = [
        SpinePlayer(
            name=p.name,
            position=p.position,
            shirt_number=p.number,
            starter=True,
            off_minute=off_minute.get(normalize_name(p.name)),
        )
        for p in team_lineup.start_xi
    ]
    bench = [
        SpinePlayer(
            name=p.name,
            position=p.position,
            shirt_number=p.number,
            starter=False,
            on_minute=on_minute.get(normalize_name(p.name)),
        )
        for p in team_lineup.bench
    ]
    return start_xi, bench


def merge_apifootball_lineups(
    spine: Spine,
    team_lineups: list["TeamLineup"],
    substitutions: list["Substitution"],
) -> Spine:
    """Populate a spine's home/away lineups + sub minutes from apifootball data.

    Teams are matched by normalized name (no guessing: an unmatched apifootball
    team is skipped). Sets ``lineups_available`` when any lineup was populated.
    Mutates and returns ``spine``.
    """
    home_key = normalize_name(spine.home_team.name or "")
    away_key = normalize_name(spine.away_team.name or "")
    for tl in team_lineups:
        start_xi, bench = spine_players_from_apifootball(tl, substitutions)
        key = normalize_name(tl.name or "")
        if key and key == home_key:
            target = spine.home_team
        elif key and key == away_key:
            target = spine.away_team
        else:
            continue
        target.lineup = start_xi
        target.bench = bench
        target.formation = tl.formation or target.formation
        target.coach = tl.coach or target.coach
    spine.lineups_available = bool(spine.home_team.lineup or spine.away_team.lineup)
    return spine
