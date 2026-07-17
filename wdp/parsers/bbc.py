"""BBC Sport live-page parser: archived HTML -> ``[Claim]`` (SPEC §4 bbc, T2.1-2.2).

Where the minute-stamped incidents actually live
------------------------------------------------
A BBC Sport live page is a big client-rendered React document. The live-text
commentary stream is loaded page-by-page over an API (``sortOrder=newestFirst``,
``pageSize=20``), so only *page 1* is embedded in a saved snapshot — and for a
finished match that page is the post-match wrap-up (wall-clock timestamps, no
in-play match minutes). The reliable, minute-stamped incident record for the match
IS embedded though: the server hydration blob ``window.__INITIAL_DATA__`` (a JSON
string literal) carries a ``live-header`` node whose ``data.sportDataEvent`` holds
the match event feed — each scorer's ``actions`` with a ``type`` ("Penalty",
"Goal", ...) and a ``timeLabel`` ("12'", "45'+5"). That feed is this parser's
source: it is BBC's own minute-stamped incident data, present in the archived
bytes, and re-parseable offline.

This parser is deliberately faithful, not generous: it emits exactly one claim per
event the feed records, mapping BBC's ``type`` string to the SPEC §3.3 controlled
vocabulary. It does not invent VAR/card/substitution claims the archived feed does
not carry (see the golden note in tests/test_bbc_parser.py). ``raw_text`` is built
from BBC's own verbatim strings (player name + type label + time label).
"""

from __future__ import annotations

import json
import re

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, sort_claims

SOURCE_ID = "bbc"
LIVE_URL_PATTERN = "https://www.bbc.com/sport/football/live/{asset_id}"

#: BBC event ``type`` (in ``sportDataEvent.*.actions[].actions[].type``) -> SPEC
#: §3.3 incident_type. Penalty appears under a scorer's ``actionType: goal`` — i.e.
#: a *scored* penalty. Unknown types fall back to ``other`` rather than guessing.
_TYPE_MAP: dict[str, IncidentType] = {
    "goal": IncidentType.GOAL,
    "own goal": IncidentType.GOAL,
    "penalty": IncidentType.PENALTY_SCORED,
    "penalty goal": IncidentType.PENALTY_SCORED,
    "missed penalty": IncidentType.PENALTY_MISSED,
    "penalty missed": IncidentType.PENALTY_MISSED,
    "yellow card": IncidentType.CARD_YELLOW,
    "red card": IncidentType.CARD_RED,
    "second yellow": IncidentType.CARD_SECOND_YELLOW,
    "second yellow card": IncidentType.CARD_SECOND_YELLOW,
    "substitution": IncidentType.SUBSTITUTION,
}

_INITIAL_DATA_MARKER = "window.__INITIAL_DATA__="


def extract_initial_data(html: str) -> dict:
    """Decode the ``window.__INITIAL_DATA__`` hydration blob into a dict.

    The value is a *JS string literal* whose contents are escaped JSON (``\\"`` etc).
    We slice the literal by scanning for its terminating unescaped quote, then
    ``json.loads`` twice: once to unescape the JS string, once to parse the JSON.
    """
    i = html.find(_INITIAL_DATA_MARKER)
    if i == -1:
        raise ValueError("window.__INITIAL_DATA__ not found in BBC HTML")
    start = html.index('"', i)
    j = start + 1
    while True:
        j = html.index('"', j)
        # count the run of backslashes immediately before this quote; an even run
        # (including zero) means the quote is unescaped and terminates the literal.
        k = j - 1
        backslashes = 0
        while k >= 0 and html[k] == "\\":
            backslashes += 1
            k -= 1
        if backslashes % 2 == 0:
            break
        j += 1
    inner_json = json.loads(html[start : j + 1])  # unescape JS string literal
    return json.loads(inner_json)  # parse the JSON payload


def _find_node(data: dict, prefix: str) -> dict | None:
    """Return the first hydration node whose (query-string) key starts with prefix."""
    for key, value in data.items():
        if key.startswith(prefix):
            return value
    return None


def _sport_data_event(initial_data: dict) -> dict:
    data = initial_data.get("data") or {}
    live_header = _find_node(data, "live-header")
    if not live_header:
        raise ValueError("live-header node not found in BBC hydration data")
    event = (live_header.get("data") or {}).get("sportDataEvent")
    if not event:
        raise ValueError("sportDataEvent not found in BBC live-header")
    return event


def _map_incident_type(bbc_type: str) -> IncidentType:
    return _TYPE_MAP.get(bbc_type.strip().lower(), IncidentType.OTHER)


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    url: str | None = None,
) -> list[Claim]:
    """Parse archived BBC live-page HTML into ``[Claim]`` (SPEC §3.2).

    ``retrieved_at`` is the archive capture time (ISO-8601 Z); it is recorded on
    every claim but is *not* part of ``claim_id`` (SPEC §2), so it never affects
    identity. ``url`` defaults to the canonical live URL derived from the page's own
    ``assetId``. Claims come back sorted deterministically by the Claim model's
    ordering (chronological + content-hash tiebreak).
    """
    html = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    initial_data = extract_initial_data(html)
    event = _sport_data_event(initial_data)

    if url is None:
        header = _find_node(initial_data.get("data") or {}, "live-header") or {}
        asset_id = (header.get("props") or {}).get("assetId")
        url = LIVE_URL_PATTERN.format(asset_id=asset_id) if asset_id else ""

    claims: list[Claim] = []
    for side in ("home", "away"):
        team = event.get(side) or {}
        team_name = team.get("fullName") or team.get("shortName") or ""
        for actor in team.get("actions") or []:
            player_name = actor.get("playerName") or ""
            for act in actor.get("actions") or []:
                type_label = (act.get("typeLabel") or {}).get("value") or act.get("type") or ""
                time_label = (act.get("timeLabel") or {}).get("value") or ""
                if not time_label:
                    continue  # no minute -> not a minute-stamped incident claim
                incident_type = _map_incident_type(act.get("type") or type_label)
                minute_raw = time_label
                raw_text = f"{player_name} {type_label} {time_label}".strip()
                description = f"{team_name} - {type_label} by {player_name}".strip()
                claim_id = make_claim_id(
                    SOURCE_ID, match_id, minute_raw, incident_type, raw_text
                )
                claims.append(
                    Claim(
                        claim_id=claim_id,
                        source_id=SOURCE_ID,
                        url=url,
                        archived_url=None,
                        archive_status="pending",
                        retrieved_at=retrieved_at,
                        match_id=match_id,
                        minute=Minute.parse(minute_raw),
                        incident_type=incident_type,
                        description=description,
                        raw_text=raw_text,
                        entities=None,
                    )
                )
    # Claim ordering is deterministic via the model's sort key.
    return sort_claims(claims)
