"""Per-match claim driver: run every incident parser over archived raw, merge (SPEC §4).

M2 "box 1" (PLAN.md T2.7 / T2.9): the per-source parsers each turn one archived raw payload
into ``[Claim]``; the driver runs them all for a match and merges the results into the single
deterministic per-match claim set that the golden ``fixtures/{match}/golden/claims.jsonl``
records. The merge is a plain union re-sorted by :func:`wdp.claim.sort_claims` — cross-source
grouping / dedup is *clustering* (SPEC §5, M3), NOT the parse stage, so every source's claim
survives here with its own content-derived ``claim_id``.

``fifa_web`` is deliberately absent from :data:`INCIDENT_PARSERS`: it carries the referee crew,
not minute-stamped incidents, so it contributes no claims (see ``wdp/parsers/fifa_web.py``).
``fdorg`` / ``apifootball`` are spine/structured sources, not claim parsers.
"""

from __future__ import annotations

from wdp.claim import Claim, sort_claims
from wdp.parsers import bbc, espn, guardian, tsdb, wikipedia

#: source_id -> (parser module exposing ``parse(raw, match_id, retrieved_at)``, raw ext).
#: Order is stable/reporting-friendly; the merged output is re-sorted regardless.
INCIDENT_PARSERS: dict[str, tuple[object, str]] = {
    "bbc": (bbc, "html"),
    "guardian": (guardian, "html"),
    "espn": (espn, "json"),
    "wikipedia": (wikipedia, "html"),
    "tsdb": (tsdb, "json"),
}


def parse_source(
    source_id: str, raw: str | bytes, *, match_id: str, retrieved_at: str
) -> list[Claim]:
    """Run one source's parser over its archived raw. Raises ``KeyError`` if unknown."""
    module, _ = INCIDENT_PARSERS[source_id]
    return module.parse(raw, match_id=match_id, retrieved_at=retrieved_at)


def merge_claims(per_source: dict[str, list[Claim]]) -> list[Claim]:
    """Merge per-source claim lists into one deterministically-sorted per-match set.

    A plain union re-sorted by :func:`wdp.claim.sort_claims` (period, minute, added, then the
    content-derived ``claim_id`` tiebreak) — order-independent of how sources are supplied.
    """
    merged: list[Claim] = []
    for claims in per_source.values():
        merged.extend(claims)
    return sort_claims(merged)
