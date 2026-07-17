"""Cluster core — type grouping + deterministic ``cluster_key`` (SPEC §5, T3.1).

Input: all claims for one match (the merged per-match claim set produced by
``wdp claims`` / ``wdp/parsers/driver.py``). Output: candidate clusters, each a
group of claims that describe *the same* on-pitch incident, with a deterministic
``cluster_key = sha256(match_id, type_group, canonical minute bucket)`` (SPEC §5).

Design (and why it is order-independent)
----------------------------------------
Two claims cluster when they share a **type group** and fall within the **minute
tolerance** for their period. SPEC §5's tolerance ("±2 same period; claims with
``added`` compare on minute+added") is a *proximity* relation, not an equivalence
relation, so there is no pure per-claim bucket function that realises it exactly.
We instead cluster by **single-linkage over the effective minute**, scoped to
``(type_group, period)``:

1. Compute each claim's *effective minute* = ``minute + added`` (SPEC §3.1: "same
   period, and (minute+added) within tolerance").
2. Partition claims by ``(type_group, period)``.
3. Within a partition, sort by effective minute and walk the sequence: a gap of
   more than :data:`TOLERANCE` minutes between consecutive claims starts a new
   cluster. So any run of claims each within ±2 of its neighbour lands in one
   cluster — "claims within ±2 of the same period/type_group land in the same
   bucket".

Determinism is guaranteed by **sorting before doing anything observable**: the
input is sorted by a total, content-derived key (period, effective minute,
minute, added, ``claim_id``) before clustering, cluster members are emitted as a
``claim_id``-sorted tuple, and the returned cluster list is sorted by a stable
key. Nothing depends on input list order, ``dict`` iteration order, or ``set``
ordering — shuffling the input yields byte-identical clusters and keys. There is
no randomness anywhere in this module.

The **canonical minute bucket** of a cluster is its *anchor* (earliest member's)
period + effective minute, so the bucket — and therefore ``cluster_key`` — is a
pure function of the cluster's membership. Distinct clusters of the same
``(match_id, type_group)`` differ in period or are >±2 apart, so their buckets
(hence keys) never collide.

Deferred to S12 (T3.2-T3.3) — edge heuristics + golden clusters
---------------------------------------------------------------
This module is CORE only. The following SPEC §5 rules are intentionally NOT
implemented here; the extension points are marked ``TODO(S12)``:

- **VAR write-up lag**: a ``var_overturn`` claim joining a ``var_check`` cluster
  up to 4 minutes later. ``var_*`` types already share the ``"var"`` type group,
  but the uniform ±2 tolerance will not bridge a 3-4 minute lag. The extension
  point is :func:`_tolerance_for`, which today returns :data:`TOLERANCE` for
  every group; S12 makes it return 4 for ``"var"``.
- **Entity-conflict splitting**: "entity agreement after alias resolution;
  conflicting entities split the cluster." Claims carry ``entities is None`` until
  alias resolution runs, so there is nothing to split on yet. The extension point
  is a post-pass over :func:`cluster`'s output (split a cluster whose members
  disagree on resolved entities); see :func:`_make_cluster`.
- **Golden cluster fixtures**: committed ``golden/clusters.jsonl`` acceptance
  files are created by S12. Do not add them here.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable

from wdp.claim import Claim, IncidentType

# --- minute tolerance (SPEC §5) ----------------------------------------------

#: ±N minute proximity for claims in the same period + type group (SPEC §5).
#: Compared on effective minute (minute + added).
TOLERANCE = 2


def _tolerance_for(type_group_: str) -> int:
    """Per-group minute tolerance. Uniform ±:data:`TOLERANCE` in CORE.

    TODO(S12): return 4 for ``"var"`` so a ``var_overturn`` written up 3-4 min
    after its ``var_check`` still joins the one VAR episode (SPEC §5 write-up lag).
    """
    return TOLERANCE


# --- type grouping (SPEC §5) -------------------------------------------------

#: Natural cluster group for each non-VAR ``IncidentType``. Every ``var_*`` type
#: is handled separately in :func:`type_group` so the whole VAR episode
#: (check + overturn / no_change) collapses to one ``"var"`` group — "one VAR
#: episode = one cluster" (SPEC §5). Penalty award + outcome share ``"penalty"``
#: (one penalty episode); the three card types share ``"card"``.
_TYPE_GROUP: dict[IncidentType, str] = {
    IncidentType.GOAL: "goal",
    IncidentType.PENALTY_AWARDED: "penalty",
    IncidentType.PENALTY_SCORED: "penalty",
    IncidentType.PENALTY_MISSED: "penalty",
    IncidentType.PENALTY_SAVED: "penalty",
    IncidentType.CARD_YELLOW: "card",
    IncidentType.CARD_RED: "card",
    IncidentType.CARD_SECOND_YELLOW: "card",
    IncidentType.SUBSTITUTION: "substitution",
    IncidentType.OFFSIDE_FLAG: "offside",
    IncidentType.OTHER: "other",
}

#: The type group every ``var_*`` incident type collapses into (SPEC §5).
VAR_GROUP = "var"


def type_group(itype: IncidentType | str) -> str:
    """Map an ``IncidentType`` to its cluster type group (SPEC §5).

    All ``var_*`` types (``var_check_*``, ``var_overturn_*``, ``var_no_change``)
    return :data:`VAR_GROUP` so one VAR episode forms one cluster. Every other
    type maps to its natural group (goal, penalty, card, substitution, offside,
    other). Accepts an :class:`IncidentType` or its bare string value.
    """
    it = itype if isinstance(itype, IncidentType) else IncidentType(itype)
    if it.value.startswith("var_"):
        return VAR_GROUP
    return _TYPE_GROUP[it]


# --- deterministic key primitives (SPEC §5) ----------------------------------


def effective_minute(claim: Claim) -> int:
    """Effective minute used for tolerance comparison: ``minute + added``.

    SPEC §3.1: clustering compares "same period, and (minute+added) within
    tolerance". So a first-half stoppage goal "45'+5" has effective minute 50.
    """
    return claim.minute.minute + claim.minute.added


def minute_bucket(period: int, eff_minute: int) -> str:
    """Canonical, period-aware minute bucket label: ``"<period>:<eff_minute>"``.

    Period is part of the bucket so the bucket (and thus ``cluster_key``) is
    period-aware and two periods never share a bucket even at the same minute.
    """
    return f"{period}:{eff_minute}"


def cluster_key(match_id: str, type_group_: str, bucket: str) -> str:
    """Deterministic ``cluster_key`` (SPEC §5).

    ``sha256(match_id | type_group | canonical minute bucket).hexdigest()`` where
    ``|`` is a literal pipe joining the three components (UTF-8). Pure function of
    its inputs — identical across runs and independent of how the claims that
    produced ``bucket`` were ordered.
    """
    payload = "|".join([match_id, type_group_, bucket])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# --- Cluster model + clustering (SPEC §5) ------------------------------------


@dataclass(frozen=True)
class Cluster:
    """A candidate incident: claims agreeing on type group + minute (SPEC §5).

    Frozen so a formed cluster is immutable. ``claim_ids`` is a ``claim_id``-sorted
    tuple (order-independent membership). ``minute_bucket`` / ``anchor_minute``
    describe the canonical bucket the ``cluster_key`` hashes.
    """

    cluster_key: str
    match_id: str
    type_group: str
    period: int
    minute_bucket: str
    anchor_minute: int
    claim_ids: tuple[str, ...]


def _sort_key(claim: Claim) -> tuple[int, int, int, int, str]:
    """Total, content-derived ordering key (independent of input list order).

    (period, effective minute, minute, added, ``claim_id``). ``claim_id`` is a
    unique, content-derived total tiebreak, so this is a strict total order.
    """
    m = claim.minute
    return (m.period, effective_minute(claim), m.minute, m.added, claim.claim_id)


def _make_cluster(
    match_id: str, type_group_: str, period: int, members: list[Claim]
) -> Cluster:
    """Build a :class:`Cluster` from a run of members (anchor = earliest member).

    TODO(S12): entity-conflict splitting — if members disagree on resolved
    ``entities`` (post alias resolution), split this run into per-entity clusters
    before building keys (SPEC §5). CORE forms one cluster per proximity run.
    """
    anchor = min(members, key=_sort_key)
    anchor_eff = effective_minute(anchor)
    bucket = minute_bucket(period, anchor_eff)
    return Cluster(
        cluster_key=cluster_key(match_id, type_group_, bucket),
        match_id=match_id,
        type_group=type_group_,
        period=period,
        minute_bucket=bucket,
        anchor_minute=anchor_eff,
        claim_ids=tuple(sorted(c.claim_id for c in members)),
    )


def cluster(claims: Iterable[Claim], *, match_id: str) -> list[Cluster]:
    """Group a match's claims into deterministic candidate clusters (SPEC §5).

    Single-linkage over effective minute within each ``(type_group, period)``
    partition: a gap of more than the group's tolerance (:func:`_tolerance_for`)
    between consecutive claims starts a new cluster. Returns clusters sorted by
    ``(type_group, period, anchor_minute, cluster_key)`` — a stable order that
    does not depend on input order, ``dict`` order, or ``set`` order. Shuffling
    ``claims`` yields an identical result. Claims from other matches are not
    filtered out; pass one match's claims (``match_id`` is what the key hashes).
    """
    ordered = sorted(claims, key=_sort_key)

    # Partition by (type_group, period). Insertion order here follows `ordered`
    # (deterministic), and the final sort makes output order independent of it.
    partitions: dict[tuple[str, int], list[Claim]] = {}
    for c in ordered:
        partitions.setdefault((type_group(c.incident_type), c.minute.period), []).append(c)

    clusters: list[Cluster] = []
    for (tg, period), members in partitions.items():
        tol = _tolerance_for(tg)
        run: list[Claim] = []
        prev_eff: int | None = None
        for c in members:  # members inherit `ordered`'s sort (by effective minute)
            eff = effective_minute(c)
            if prev_eff is not None and eff - prev_eff > tol:
                clusters.append(_make_cluster(match_id, tg, period, run))
                run = []
            run.append(c)
            prev_eff = eff
        if run:
            clusters.append(_make_cluster(match_id, tg, period, run))

    clusters.sort(key=lambda cl: (cl.type_group, cl.period, cl.anchor_minute, cl.cluster_key))
    return clusters
