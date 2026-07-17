"""TheSportsDB timeline parser: archived timeline JSON -> ``[Claim]`` (SPEC §4 tsdb, T2.7).

Where the minute-stamped incidents live
---------------------------------------
TheSportsDB's ``lookuptimeline.php`` payload is a single ``timeline`` array of typed,
minute-stamped events (SPEC §4 "timeline endpoint"). Each entry carries a coarse type
(``strTimeline``: ``Goal`` / ``Card`` / ``subst``), a finer detail (``strTimelineDetail``:
``Penalty`` / ``Normal Goal`` / ``Yellow Card`` / ``Substitution N`` ...), a running match
minute (``intTime``), the player (``strPlayer``, plus ``strAssist`` for the assister or the
player coming off in a substitution) and the team (``strTeam``). That is tsdb's
minute-stamped incident record, present in the archived bytes and re-parseable offline.

tsdb is a *supplementary* tier-3 attester only (SPEC §4 / §11): crowd-sourced, never
quorum-completing. This parser is faithful, not generous (mirroring ``wdp/parsers/espn.py``):
it emits exactly one claim per timeline entry whose ``strTimeline``/``strTimelineDetail``
maps to a SPEC §3.3 incident type, and skips anything it cannot classify rather than
guessing. tsdb's timeline carries no VAR-typed entries for the fixtures; the VAR narrative
for these matches lives in the Guardian minute-by-minute (see ``wdp/parsers/guardian.py``).

Honesty note (SPEC §4 "supplementary attester"): tsdb records no stoppage-time offset —
the 45'+5 goal in the fd537409 fixture is stamped ``intTime`` ``45`` — and its goal list is
often incomplete (fd537409's 85' goal is absent). The parser reproduces exactly what the
archived timeline contains; it does not backfill from richer sources.
"""

from __future__ import annotations

import json

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, sort_claims

SOURCE_ID = "tsdb"


def _classify(timeline: str, detail: str) -> IncidentType | None:
    """Map a tsdb ``(strTimeline, strTimelineDetail)`` pair to a SPEC §3.3 type.

    Returns ``None`` for an entry that carries no mappable incident (so the caller
    drops it rather than emitting ``other`` noise). Detail is checked most-specific
    first so a second yellow is not mistaken for a plain caution.
    """
    kind = (timeline or "").strip().lower()
    det = (detail or "").strip().lower()
    if kind == "goal":
        if "penalty" in det:
            return IncidentType.PENALTY_SCORED
        # own goals and normal goals alike are a ``goal`` incident (SPEC §3.3).
        return IncidentType.GOAL
    if kind == "card":
        if "second yellow" in det or "yellow red" in det or "second booking" in det:
            return IncidentType.CARD_SECOND_YELLOW
        if "red" in det:
            return IncidentType.CARD_RED
        if "yellow" in det:
            return IncidentType.CARD_YELLOW
        return None
    if kind in ("subst", "substitution"):
        return IncidentType.SUBSTITUTION
    return None


def _describe(entry: dict, incident_type: IncidentType) -> str:
    """Human-readable ``description`` from the timeline entry's own fields."""
    player = (entry.get("strPlayer") or "").strip()
    team = (entry.get("strTeam") or "").strip()
    assist = (entry.get("strAssist") or "").strip()
    detail = (entry.get("strTimelineDetail") or entry.get("strTimeline") or "").strip()
    if incident_type is IncidentType.SUBSTITUTION and assist:
        return f"{team}: {player} on for {assist}".strip()
    base = f"{team}: {player}".strip(": ").strip()
    return f"{base} — {detail}".strip(" —") if detail else base


def _raw_text(entry: dict, minute_raw: str) -> str:
    """Verbatim-ish locator built from the entry's own fields (feeds ``claim_id``)."""
    detail = (entry.get("strTimelineDetail") or entry.get("strTimeline") or "").strip()
    player = (entry.get("strPlayer") or "").strip()
    team = (entry.get("strTeam") or "").strip()
    return f"{detail} — {player} ({team}) {minute_raw}'".strip()


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    url: str | None = None,
) -> list[Claim]:
    """Parse an archived TheSportsDB timeline into ``[Claim]`` (SPEC §3.2).

    Walks the ``timeline`` array, classifies each entry to the SPEC §3.3 vocabulary,
    and derives the :class:`Minute` from ``intTime`` (tsdb keeps a running match minute
    with no stoppage offset). ``retrieved_at`` is recorded but excluded from ``claim_id``
    (SPEC §2). Claims come back deterministically sorted.
    """
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    payload = json.loads(text)
    entries = payload.get("timeline") or []

    claims: list[Claim] = []
    for entry in entries:
        incident_type = _classify(entry.get("strTimeline") or "", entry.get("strTimelineDetail") or "")
        if incident_type is None:
            continue  # non-incident / unmappable entry
        minute_raw = str(entry.get("intTime") or "").strip()
        if not minute_raw or not any(ch.isdigit() for ch in minute_raw):
            continue  # no minute -> not a minute-stamped incident claim

        claim_url = url
        if claim_url is None:
            event_id = (entry.get("idEvent") or "").strip()
            claim_url = f"https://www.thesportsdb.com/event/{event_id}" if event_id else ""

        raw_text = _raw_text(entry, minute_raw)
        claim_id = make_claim_id(SOURCE_ID, match_id, minute_raw, incident_type, raw_text)
        claims.append(
            Claim(
                claim_id=claim_id,
                source_id=SOURCE_ID,
                url=claim_url,
                archived_url=None,
                archive_status="pending",
                retrieved_at=retrieved_at,
                match_id=match_id,
                minute=Minute.parse(minute_raw),
                incident_type=incident_type,
                description=_describe(entry, incident_type),
                raw_text=raw_text,
                entities=None,
            )
        )
    return sort_claims(claims)
