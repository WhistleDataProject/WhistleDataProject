"""ESPN commentary parser: archived summary JSON -> ``[Claim]`` (SPEC §4 espn, T2.4).

Where the minute-stamped incidents live
---------------------------------------
ESPN's ``site.api.espn.com`` summary payload carries two parallel play streams:
``commentary`` (the full prose minute-by-minute, ~100+ entries) and ``keyEvents``
(ESPN's own curated, *structured* incident feed). ``keyEvents`` is the reliable
source here: each entry is a typed play with a ``type`` (``type.type`` slug like
``penalty---scored``, ``goal---header``, ``substitution``, ``yellow-card``), a
``clock`` (``displayValue`` "12'", "45'+5'"), a ``period.number`` (1,2 halves;
3,4 ET; 5 shootout — same scheme as SPEC §3.1), ``scoringPlay``, ``team`` and
``participants``. That is ESPN's minute-stamped incident record, present in the
archived bytes and re-parseable offline.

This parser is faithful, not generous (mirroring ``wdp/parsers/bbc.py``): it emits
exactly one claim per keyEvent whose ``type`` maps to a SPEC §3.3 incident type, and
skips the non-incident plays (kickoff, half boundaries, drinks/injury delays, end of
regulation). ESPN's structured keyEvents feed carries no VAR-typed play for the
fixtures; the VAR narrative for these matches lives in the Guardian minute-by-minute
(see ``wdp/parsers/guardian.py``). ``raw_text`` is ESPN's own verbatim play text.
"""

from __future__ import annotations

import json

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, sort_claims

SOURCE_ID = "espn"

#: ESPN keyEvent ``type.type`` slug -> SPEC §3.3 incident_type. Only incident-bearing
#: types are listed; every other slug (kickoff, halftime, start-2nd-half, start-delay,
#: end-delay, end-regular-time, end-of-game, ...) is skipped, not guessed at. ``goal---*``
#: and ``penalty---*`` variants beyond these are handled by the prefix fallback in
#: :func:`_map_incident_type`.
_TYPE_MAP: dict[str, IncidentType] = {
    "goal": IncidentType.GOAL,
    "own-goal": IncidentType.GOAL,
    "penalty---scored": IncidentType.PENALTY_SCORED,
    "penalty---missed": IncidentType.PENALTY_MISSED,
    "penalty---saved": IncidentType.PENALTY_SAVED,
    "yellow-card": IncidentType.CARD_YELLOW,
    "red-card": IncidentType.CARD_RED,
    "yellow-red-card": IncidentType.CARD_SECOND_YELLOW,
    "second-yellow": IncidentType.CARD_SECOND_YELLOW,
    "substitution": IncidentType.SUBSTITUTION,
}


def _map_incident_type(type_slug: str) -> IncidentType | None:
    """Map an ESPN ``type.type`` slug to an incident type, or ``None`` to skip.

    Returns ``None`` for non-incident plays so the caller drops them entirely (rather
    than emitting ``other`` noise). ``goal---header`` / ``goal---volley`` etc. fall
    through the prefix branch to :data:`IncidentType.GOAL`; an unrecognised
    ``penalty---*`` variant is treated as an awarded penalty rather than dropped.
    """
    slug = (type_slug or "").strip().lower()
    if not slug:
        return None
    if slug in _TYPE_MAP:
        return _TYPE_MAP[slug]
    if slug.startswith("goal"):
        return IncidentType.GOAL
    if slug.startswith("penalty---"):
        return IncidentType.PENALTY_AWARDED
    return None


def _commentary_url(payload: dict) -> str:
    """ESPN's own canonical commentary URL from the header links (best effort)."""
    for link in (payload.get("header") or {}).get("links") or []:
        rel = link.get("rel") or []
        if "commentary" in rel and link.get("href"):
            return link["href"]
    event_id = (payload.get("header") or {}).get("id")
    return f"https://www.espn.com/soccer/commentary/_/gameId/{event_id}" if event_id else ""


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    url: str | None = None,
) -> list[Claim]:
    """Parse archived ESPN summary JSON into ``[Claim]`` (SPEC §3.2).

    Reads the ``keyEvents`` array, maps each incident-bearing play to the SPEC §3.3
    vocabulary, and derives the :class:`Minute` from ESPN's ``clock.displayValue`` +
    authoritative ``period.number``. ``retrieved_at`` is recorded but excluded from
    ``claim_id`` (SPEC §2). Claims come back deterministically sorted.
    """
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    payload = json.loads(text)
    if url is None:
        url = _commentary_url(payload)

    claims: list[Claim] = []
    for event in payload.get("keyEvents") or []:
        type_obj = event.get("type") or {}
        incident_type = _map_incident_type(type_obj.get("type") or "")
        if incident_type is None:
            continue  # non-incident play (kickoff, delay, half boundary, ...)

        minute_raw = (event.get("clock") or {}).get("displayValue") or ""
        if not minute_raw:
            continue  # no clock -> not a minute-stamped incident claim
        period = (event.get("period") or {}).get("number")

        team_name = (event.get("team") or {}).get("displayName") or ""
        type_label = type_obj.get("text") or type_obj.get("type") or ""
        raw_text = (event.get("text") or "").strip()
        if not raw_text:
            # Fall back to a synthesized locator so the claim is still identifiable.
            raw_text = f"{type_label} {minute_raw}".strip()
        description = f"{team_name} - {type_label}".strip(" -") if team_name else type_label

        claim_id = make_claim_id(SOURCE_ID, match_id, minute_raw, incident_type, raw_text)
        claims.append(
            Claim(
                claim_id=claim_id,
                source_id=SOURCE_ID,
                url=url,
                archived_url=None,
                archive_status="pending",
                retrieved_at=retrieved_at,
                match_id=match_id,
                minute=Minute.parse(minute_raw, period=period),
                incident_type=incident_type,
                description=description,
                raw_text=raw_text,
                entities=None,
            )
        )
    return sort_claims(claims)
