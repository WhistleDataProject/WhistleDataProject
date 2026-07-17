"""FIFA.com match-page parser: archived HTML -> referee crew (SPEC §4 fifa_web, T2.6).

What fifa_web carries
---------------------
Unlike the press live-text and the ESPN/tsdb timelines, a FIFA match page is an
*authority framing* source (SPEC §4 / §11): its payload is not a minute-by-minute
incident stream but the match's **referee crew** — the labelled match officials
(SPEC §3.3 roles: ``main`` / ``var`` / ``avar`` / ``ar1`` / ``ar2`` / ``fourth``). SPEC §4
names exactly this for the source: "match page HTML, referee crew extraction".

Why ``parse`` returns no incident claims
----------------------------------------
A :class:`~wdp.claim.Claim` is a *minute-stamped incident* (SPEC §3.2: it requires a
:class:`~wdp.claim.Minute` and an :class:`~wdp.claim.IncidentType` from the §3.3
vocabulary). A referee assignment is neither minute-stamped nor an incident, and §3.3 has
no "referee" type — so representing the crew as claims would mean fabricating a minute and
an incident_type the page does not support. This parser therefore keeps the two concerns
honest and separate: :func:`parse_referee_crew` returns the structured crew (the real
fifa_web payload, which feeds the spine / ``wdp/entities.py`` and the who-refereed context,
not the incident stream), and :func:`parse` returns ``[]`` — fifa_web contributes no
minute-stamped incident claims. There is no ``fifa_web`` golden fixture for any match
because no fifa_web raw was captured in ``fixtures/`` (the WC-2026 FIFA match markup was not
resolvable offline; see ``wdp/archive/fifa_web.py``); the crew extractor is exercised
against representative markup in the unit tests instead.
"""

from __future__ import annotations

from wdp.archive.fifa_web import RefereeCrewMember, extract_referee_crew
from wdp.claim import Claim

SOURCE_ID = "fifa_web"

__all__ = ["SOURCE_ID", "RefereeCrewMember", "parse_referee_crew", "parse"]


def parse_referee_crew(raw: str | bytes) -> list[RefereeCrewMember]:
    """Extract the labelled referee crew from an archived FIFA match page (SPEC §3.3).

    Delegates to :func:`wdp.archive.fifa_web.extract_referee_crew` (single source of the
    role-label -> role mapping; no duplication). Returns crew members in page order,
    deduplicated on ``(role, name)``. This is fifa_web's real, structured payload.
    """
    html = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    return extract_referee_crew(html)


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    url: str | None = None,
) -> list[Claim]:
    """Parse an archived FIFA match page into ``[Claim]`` (SPEC §3.2).

    fifa_web carries the referee crew, not a minute-stamped incident timeline, and SPEC §3.3
    has no incident type for a refereeing assignment — so this parser emits **no** incident
    claims (returning ``[]`` rather than fabricating minutes/types the page cannot support).
    Use :func:`parse_referee_crew` for the crew. The signature mirrors the other per-source
    parsers so the merged-claims driver can call every source uniformly.
    """
    return []
