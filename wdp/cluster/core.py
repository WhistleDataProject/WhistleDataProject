"""Cluster core + edge heuristics — type grouping, deterministic ``cluster_key``,
VAR write-up lag, stoppage-time reconciliation, entity-conflict splitting
(SPEC §5, T3.1-T3.3).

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
We instead cluster by **single-linkage over the (reconciled) effective minute**,
scoped to ``(type_group, period)``:

1. Compute each claim's *cluster minute* — normally ``minute + added`` (SPEC §3.1),
   but with the **stoppage-notation reconciliation** below applied.
2. Partition claims by ``(type_group, period)``.
3. Within a partition, sort by cluster minute and walk the sequence: a gap of more
   than the group's :func:`_tolerance_for` between consecutive claims starts a new
   cluster. So any run of claims each within tolerance of its neighbour lands in
   one cluster.
4. Split each proximity run by **resolved entity** (post-pass): members that
   disagree on their resolved ``entities`` are separate incidents (SPEC §5).

Edge heuristics (S12, SPEC §5)
------------------------------
- **VAR write-up lag** (:func:`_tolerance_for`): every ``var_*`` type already
  shares the ``"var"`` type group (so check + overturn / no_change collapse to one
  episode); the ``"var"`` group additionally uses a **±4** minute tolerance so a
  ``var_overturn`` / ``var_no_change`` written up 3-4 min after its ``var_check``
  still joins the one VAR episode. Non-VAR groups keep ±2.

- **Stoppage-time notation reconciliation** (:func:`_cluster_minute`): sources
  disagree on how to notate a stoppage-time incident — one writes a bare boundary
  minute ("45'"), another the explicit added time ("45'+5"). Both denote the same
  clock reading. So for *proximity comparison only*, a claim whose base ``minute``
  equals its period's regulation boundary (45 / 90 / 105 / 120) collapses to that
  boundary regardless of ``added``. That reconciles "45'" (eff 45) and "45'+5"
  (eff 50) into one cluster, while a period-1 "45+2" (eff 47) and a period-2 "47'"
  (eff 47) stay apart because they are in different ``(type_group, period)``
  partitions. The canonical bucket still hashes the anchor's *real* effective
  minute (``minute + added``), so keys are unchanged for non-stoppage clusters.

- **Entity-conflict splitting** (:func:`_split_by_entity`): within a proximity run,
  members are grouped by a canonical **entity signature** (sorted-key JSON of the
  resolved ``entities`` dict). Members with ``entities`` ``None``/empty have no
  signature and do NOT force a split. If the run holds **≤1** distinct non-empty
  signature it stays one cluster (CORE behaviour; every fixture claim is still
  ``entities=None`` pre-resolution, so real goldens are unaffected). If it holds
  **≥2** distinct non-empty signatures the run splits into one cluster per
  signature (signature-less members attach to the lexicographically smallest
  signature, deterministically). To keep ``cluster_key`` unique when two split
  clusters share a minute bucket, a split cluster's bucket is disambiguated with a
  stable suffix ``"#<first-8-hex of sha256(signature)>"``; non-split clusters keep
  the plain ``"<period>:<eff>"`` bucket, so S11 keys/goldens do not move.

Determinism is guaranteed by **sorting before doing anything observable**: the
input is sorted by a total, content-derived key before clustering, each partition
is re-sorted by (cluster minute, effective minute, minute, added, ``claim_id``),
split groups are ordered by signature, cluster members are emitted as a
``claim_id``-sorted tuple, and the returned cluster list is sorted by a stable
key. Nothing depends on input list order, ``dict`` iteration order, or ``set``
ordering — shuffling the input yields byte-identical clusters and keys. There is
no randomness anywhere in this module.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Iterable

from wdp.claim import Claim, IncidentType

# --- minute tolerance (SPEC §5) ----------------------------------------------

#: ±N minute proximity for claims in the same period + type group (SPEC §5).
#: Compared on the (reconciled) cluster minute.
TOLERANCE = 2

#: VAR write-up lag: a var_overturn / var_no_change joins its var_check cluster up
#: to 4 minutes later (SPEC §5). Applied to the ``"var"`` type group only.
VAR_TOLERANCE = 4


def _tolerance_for(type_group_: str) -> int:
    """Per-group minute tolerance (SPEC §5).

    Returns :data:`VAR_TOLERANCE` (4) for the ``"var"`` group so a ``var_overturn``
    written up 3-4 min after its ``var_check`` still joins the one VAR episode
    (write-up lag); every other group uses the uniform ±:data:`TOLERANCE` (2).
    """
    return VAR_TOLERANCE if type_group_ == VAR_GROUP else TOLERANCE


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

#: Regulation boundary minute of each period (SPEC §3.1): a base minute equal to
#: the boundary is the stoppage phase of that period, however a source notates it.
_PERIOD_BOUNDARY: dict[int, int] = {1: 45, 2: 90, 3: 105, 4: 120}


def effective_minute(claim: Claim) -> int:
    """Effective minute: ``minute + added`` (SPEC §3.1).

    Used for the canonical bucket / anchor. So a first-half stoppage goal "45'+5"
    has effective minute 50. (For *proximity* comparison the clusterer uses
    :func:`_cluster_minute`, which reconciles stoppage notation.)
    """
    return claim.minute.minute + claim.minute.added


def _cluster_minute(claim: Claim) -> int:
    """Minute used for *proximity* comparison, with stoppage-notation reconciled.

    Normally ``minute + added``. But a claim whose base ``minute`` equals its
    period's regulation boundary (:data:`_PERIOD_BOUNDARY`) is in that period's
    stoppage phase however the source spelled it, so it collapses to the boundary
    minute — reconciling a bare "45'" with an explicit "45'+5" (both period-1
    stoppage) into one cluster. A period-2 "47'" is minute 47 (not a boundary) and
    lives in a different period partition, so it never merges with a period-1
    "45+2". Boundary claims already carrying ``added`` collapse to the same
    boundary, so they cluster with the bare-boundary claims too.
    """
    m = claim.minute
    if _PERIOD_BOUNDARY.get(m.period) == m.minute:
        return m.minute
    return m.minute + m.added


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


# --- entity signature (SPEC §5 entity-conflict splitting) ---------------------


def _entity_sig(claim: Claim) -> str | None:
    """Canonical resolved-entity signature, or ``None`` when unresolved/empty.

    ``entities`` is ``None`` until alias resolution (``wdp/entities.py``) runs; an
    empty dict is likewise treated as "no signature". Otherwise the signature is
    the sorted-key JSON of the ``entities`` dict, so two claims resolved to the
    same entities share a byte-identical signature regardless of key order.
    """
    ents = claim.entities
    if not ents:
        return None
    return json.dumps(ents, sort_keys=True, ensure_ascii=False)


# --- Cluster model + clustering (SPEC §5) ------------------------------------


@dataclass(frozen=True)
class Cluster:
    """A candidate incident: claims agreeing on type group + minute (SPEC §5).

    Frozen so a formed cluster is immutable. ``claim_ids`` is a ``claim_id``-sorted
    tuple (order-independent membership). ``minute_bucket`` / ``anchor_minute``
    describe the canonical bucket the ``cluster_key`` hashes. When an entity
    conflict splits a proximity run, ``minute_bucket`` carries a stable
    ``"#<sighash>"`` suffix so co-located split clusters keep distinct keys.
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


def _partition_sort_key(claim: Claim) -> tuple[int, int, int, int, str]:
    """Ordering within a ``(type_group, period)`` partition.

    Sorts by *cluster minute* first so the single-linkage walk sees a
    non-decreasing sequence (stoppage-collapsed claims sit next to their boundary),
    then by the total :func:`_sort_key` tail for a strict, content-derived order.
    """
    m = claim.minute
    return (_cluster_minute(claim), effective_minute(claim), m.minute, m.added, claim.claim_id)


def _make_cluster(
    match_id: str,
    type_group_: str,
    period: int,
    members: list[Claim],
    *,
    entity_sig: str | None = None,
) -> Cluster:
    """Build a :class:`Cluster` from a group of members (anchor = earliest member).

    The bucket hashes the anchor's *real* effective minute. When ``entity_sig`` is
    given (an entity-conflict split occurred) the bucket is disambiguated with a
    stable ``"#<first-8-hex sha256(sig)>"`` suffix so two co-located split clusters
    get distinct ``cluster_key``s; without it the bucket is the plain
    ``"<period>:<eff>"`` (so non-split clusters keep their S11 keys).
    """
    anchor = min(members, key=_sort_key)
    anchor_eff = effective_minute(anchor)
    bucket = minute_bucket(period, anchor_eff)
    if entity_sig is not None:
        sighash = hashlib.sha256(entity_sig.encode("utf-8")).hexdigest()[:8]
        bucket = f"{bucket}#{sighash}"
    return Cluster(
        cluster_key=cluster_key(match_id, type_group_, bucket),
        match_id=match_id,
        type_group=type_group_,
        period=period,
        minute_bucket=bucket,
        anchor_minute=anchor_eff,
        claim_ids=tuple(sorted(c.claim_id for c in members)),
    )


def _split_by_entity(
    match_id: str, type_group_: str, period: int, run: list[Claim]
) -> list[Cluster]:
    """Split a proximity ``run`` into per-entity clusters (SPEC §5).

    Groups members by :func:`_entity_sig`. With ≤1 distinct non-empty signature the
    run stays a single cluster (signature-less members ride along; this is the CORE
    path every fixture takes pre-resolution). With ≥2 distinct non-empty signatures
    the run splits into one cluster per signature; signature-less members attach to
    the lexicographically smallest signature. Output is ordered by signature for
    determinism; the caller re-sorts the full cluster list anyway.
    """
    sigs = sorted({s for c in run if (s := _entity_sig(c)) is not None})
    if len(sigs) <= 1:
        # No conflict: one cluster, plain bucket (unchanged S11 key).
        return [_make_cluster(match_id, type_group_, period, run)]

    smallest = sigs[0]
    groups: dict[str, list[Claim]] = {s: [] for s in sigs}
    for c in run:
        sig = _entity_sig(c)
        groups[sig if sig is not None else smallest].append(c)
    return [
        _make_cluster(match_id, type_group_, period, groups[s], entity_sig=s)
        for s in sigs
    ]


def cluster(claims: Iterable[Claim], *, match_id: str) -> list[Cluster]:
    """Group a match's claims into deterministic candidate clusters (SPEC §5).

    Single-linkage over the reconciled cluster minute within each
    ``(type_group, period)`` partition — a gap of more than the group's
    :func:`_tolerance_for` between consecutive claims starts a new run — then each
    run is split by resolved entity (:func:`_split_by_entity`). Returns clusters
    sorted by ``(type_group, period, anchor_minute, cluster_key)`` — a stable order
    independent of input order, ``dict`` order, or ``set`` order. Shuffling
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
        members = sorted(members, key=_partition_sort_key)
        run: list[Claim] = []
        prev_cm: int | None = None
        for c in members:  # non-decreasing cluster minute (see _partition_sort_key)
            cm = _cluster_minute(c)
            if prev_cm is not None and cm - prev_cm > tol:
                clusters.extend(_split_by_entity(match_id, tg, period, run))
                run = []
            run.append(c)
            prev_cm = cm
        if run:
            clusters.extend(_split_by_entity(match_id, tg, period, run))

    clusters.sort(key=lambda cl: (cl.type_group, cl.period, cl.anchor_minute, cl.cluster_key))
    return clusters
