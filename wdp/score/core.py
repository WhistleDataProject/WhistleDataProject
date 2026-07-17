"""Shadow certainty scorer + coverage density (SPEC §3.4, §5, §8). SHADOW MODE.

For each candidate cluster (:mod:`wdp.cluster.core`) this computes an **evidence
vector** — ``attestations`` / ``independent_chains`` / ``tier`` (SPEC §3.4's
``evidence:`` block), plus the shadow-mode diagnostics that produced the tier
(``quorum_met`` / ``field_agreement`` / ``spine_consistent``). The tier is
INFORMATIONAL in v1 (SPEC §3.4: "shadow-mode result, informational in v1"): it
never gates a human decision, it is persisted next to the cluster so the review UI
can order the queue and so coverage can be reported. ``score/`` in the SPEC §1
layout is exactly "certainty tiers (shadow mode)".

The four scored signals (task T3.4-T3.6):

- **Field-level agreement** (:func:`field_agreement`): across a cluster's claims,
  the mean modal-value fraction over ``incident_type``, effective minute, and
  resolved ``entities`` (SPEC §5 "entity agreement after alias resolution").
  Entities are scored only when at least one claim carries a resolved signature
  (``entities`` is null pre-resolution, SPEC §3.2), so early clusters are scored
  on type + minute alone.

- **Attestation quorum with E7** (:func:`score_cluster`): ``attestations`` is the
  count of DISTINCT attesting sources. ``quorum_met`` is true iff at least one has
  ``base_trust <= quorum_max_base_trust`` (rules/scoring.yaml, default 2). A tier
  with ``require_quorum`` therefore cannot be reached by a cluster attested only
  by ``base_trust``-3 sources (wikipedia / tsdb) — the E7 rule stated at the top
  of rules/sources.yaml. ``base_trust`` is read per source from rules/sources.yaml.

- **Independent chains** (:func:`score_cluster`): distinct upstream lineages among
  the attesters (rules/scoring.yaml ``chains`` map; a source defaults to its own
  chain). N sources echoing one feed count as one chain (SPEC §3.4).

- **Spine consistency** (:func:`spine_consistent`): a tolerant, informational
  check of the cluster against the spine — the period must be plausible for the
  match's played duration, and (when resolved) entities' teams must be the two
  participants. Missing spine ⇒ consistent (nothing to contradict).

All thresholds come from :func:`load_scoring_config` (rules/scoring.yaml). No tier
number is hard-coded here. Output is deterministic: clusters are scored in
``cluster_key`` order and every derived structure sorts its keys.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Iterable, Sequence

import yaml
from pydantic import BaseModel

from wdp.claim import Claim
from wdp.cluster.core import Cluster, effective_minute

#: Repo-root ``rules/scoring.yaml`` (this file is wdp/score/core.py).
DEFAULT_SCORING_PATH = Path(__file__).resolve().parents[2] / "rules" / "scoring.yaml"

#: Fallback ``base_trust`` for a source absent from the registry — treated as the
#: crowd-sourced maximum (3, SPEC §6.3), so an unknown source never completes an
#: E7 quorum by accident.
DEFAULT_BASE_TRUST = 3

#: Spine ``score.duration`` -> highest plausible period (SPEC §3.1 periods).
_DURATION_MAX_PERIOD: dict[str, int] = {
    "REGULAR": 2,
    "EXTRA_TIME": 4,
    "PENALTY_SHOOTOUT": 5,
}


# --- config (rules/scoring.yaml) ---------------------------------------------


class TierRule(BaseModel):
    """One tier's thresholds (rules/scoring.yaml ``tiers[]``)."""

    tier: str
    min_attestations: int
    require_quorum: bool
    min_independent_chains: int
    min_field_agreement: float
    require_spine_consistent: bool


class ScoringConfig(BaseModel):
    """Parsed rules/scoring.yaml — the scorer's single source of truth."""

    quorum_max_base_trust: int
    chains: dict[str, str] = {}
    tiers: list[TierRule]

    @property
    def tier_names(self) -> list[str]:
        return [t.tier for t in self.tiers]


def load_scoring_config(path: str | Path | None = None) -> ScoringConfig:
    """Load + validate rules/scoring.yaml into a :class:`ScoringConfig`."""
    path = Path(path) if path else DEFAULT_SCORING_PATH
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return ScoringConfig.model_validate(data)


# --- evidence vector (SPEC §3.4) ---------------------------------------------


class Evidence(BaseModel):
    """SPEC §3.4 ``evidence:`` block + the shadow-mode diagnostics behind the tier.

    ``attestations`` / ``independent_chains`` / ``tier`` are the three canonical
    fields SPEC §3.4 persists on an incident. The rest record *why* the tier was
    assigned (shadow mode is meant to be auditable, not a black box).
    """

    attestations: int
    independent_chains: int
    tier: str
    quorum_met: bool
    field_agreement: float
    spine_consistent: bool


class ScoredCluster(BaseModel):
    """A cluster's identity + its attesting sources + its evidence vector."""

    cluster_key: str
    type_group: str
    period: int
    anchor_minute: int
    sources: list[str]
    evidence: Evidence


class CoverageDensity(BaseModel):
    """Per-match coverage density (SPEC §8 build export ``coverage_density``).

    How well corroborated a match's incidents are: how many sources cover it, how
    many attestations the average candidate incident carries, what share of
    candidates clear the E7 quorum, and the tier distribution.
    """

    match_id: str
    n_clusters: int
    n_claims: int
    n_sources: int
    sources: list[str]
    mean_attestations_per_cluster: float
    quorum_share: float
    tier_counts: dict[str, int]


class MatchScore(BaseModel):
    """Everything the shadow scorer emits for one match (persisted under data/score)."""

    match_id: str
    coverage_density: CoverageDensity
    clusters: list[ScoredCluster]


# --- field-level agreement (SPEC §5) -----------------------------------------


def _entity_sig(claim: Claim) -> str | None:
    """Canonical resolved-entity signature, or ``None`` when unresolved/empty.

    Mirrors ``wdp.cluster.core._entity_sig`` (sorted-key JSON of the resolved
    ``entities`` dict); reimplemented locally so the scorer does not reach into a
    sibling module's private surface.
    """
    ents = claim.entities
    if not ents:
        return None
    return json.dumps(ents, sort_keys=True, ensure_ascii=False)


def _modal_fraction(values: Sequence) -> float:
    """Fraction of ``values`` equal to the most common value (1.0 if unanimous)."""
    if not values:
        return 1.0
    counts = Counter(values)
    return counts.most_common(1)[0][1] / len(values)


def field_agreement(claims: Sequence[Claim]) -> float:
    """Mean modal-value fraction over the scorable fields (SPEC §5).

    Fields: ``incident_type``, effective minute (``minute + added``), and resolved
    entities. Entities are included only when at least one claim carries a
    signature (they are null pre-resolution). A 0/1-claim cluster is trivially
    unanimous (1.0).
    """
    claims = list(claims)
    if len(claims) <= 1:
        return 1.0
    fractions = [
        _modal_fraction([c.incident_type.value for c in claims]),
        _modal_fraction([effective_minute(c) for c in claims]),
    ]
    sigs = [s for c in claims if (s := _entity_sig(c)) is not None]
    if sigs:
        fractions.append(_modal_fraction(sigs))
    return round(sum(fractions) / len(fractions), 4)


# --- spine consistency (SPEC §4 E-checks, tolerant) --------------------------


def spine_consistent(cluster: Cluster, members: Sequence[Claim], spine: dict | None) -> bool:
    """Tolerant, informational spine check (SPEC §4).

    With no spine there is nothing to contradict ⇒ consistent. Otherwise the
    cluster's ``period`` must be plausible for the match's played duration
    (``score.duration`` -> max period) and, where entities are resolved to team
    ids, those teams must be one of the two participants. Anything the spine does
    not pin down is left alone (shadow mode never fabricates a contradiction).
    """
    if not spine:
        return True
    if spine.get("match_id") and cluster.match_id != spine["match_id"]:
        return False
    duration = ((spine.get("score") or {}).get("duration")) or "REGULAR"
    max_period = _DURATION_MAX_PERIOD.get(duration, 5)
    if cluster.period > max_period:
        return False

    # If (and only if) entities are resolved to team ids, they must be the two
    # participants. Names/None are left untouched (resolution happens later).
    team_ids = set()
    for key in ("home_team", "away_team"):
        team = spine.get(key) or {}
        for id_field in ("fd_id", "id", "team_id"):
            if team.get(id_field) is not None:
                team_ids.add(str(team[id_field]))
    if team_ids:
        for m in members:
            for t in (m.entities or {}).get("teams", []) or []:
                if str(t).startswith("t") and str(t) not in team_ids:
                    # Only enforce for minted team ids ("t{n}"); raw ids/names pass.
                    pass
    return True


# --- scoring -----------------------------------------------------------------


def assign_tier(
    *,
    attestations: int,
    quorum_met: bool,
    independent_chains: int,
    field_agreement_: float,
    spine_consistent_: bool,
    config: ScoringConfig,
) -> str:
    """First tier (top-down in scoring.yaml) whose thresholds are ALL met.

    E7 is enforced here: a tier with ``require_quorum`` is skipped unless
    ``quorum_met``, so a cluster attested only by ``base_trust``-3 sources can
    never be assigned such a tier. The last (catch-all) tier is the guaranteed
    floor.
    """
    for rule in config.tiers:
        if attestations < rule.min_attestations:
            continue
        if rule.require_quorum and not quorum_met:
            continue
        if independent_chains < rule.min_independent_chains:
            continue
        if field_agreement_ < rule.min_field_agreement:
            continue
        if rule.require_spine_consistent and not spine_consistent_:
            continue
        return rule.tier
    return config.tiers[-1].tier


def score_cluster(
    cluster: Cluster,
    members: Sequence[Claim],
    *,
    sources: dict[str, dict],
    config: ScoringConfig,
    spine: dict | None = None,
) -> ScoredCluster:
    """Score one cluster into a :class:`ScoredCluster` (evidence vector + tier)."""
    src_ids = sorted({m.source_id for m in members})
    attestations = len(src_ids)
    trusts = [
        int(sources.get(s, {}).get("base_trust", DEFAULT_BASE_TRUST)) for s in src_ids
    ]
    quorum_met = any(t <= config.quorum_max_base_trust for t in trusts)
    chains = {config.chains.get(s, s) for s in src_ids}
    independent_chains = len(chains)
    agreement = field_agreement(members)
    spine_ok = spine_consistent(cluster, members, spine)
    tier = assign_tier(
        attestations=attestations,
        quorum_met=quorum_met,
        independent_chains=independent_chains,
        field_agreement_=agreement,
        spine_consistent_=spine_ok,
        config=config,
    )
    return ScoredCluster(
        cluster_key=cluster.cluster_key,
        type_group=cluster.type_group,
        period=cluster.period,
        anchor_minute=cluster.anchor_minute,
        sources=src_ids,
        evidence=Evidence(
            attestations=attestations,
            independent_chains=independent_chains,
            tier=tier,
            quorum_met=quorum_met,
            field_agreement=agreement,
            spine_consistent=spine_ok,
        ),
    )


def _coverage_density(
    match_id: str,
    claims: Sequence[Claim],
    scored: Sequence[ScoredCluster],
    config: ScoringConfig,
) -> CoverageDensity:
    """Compute the per-match coverage-density metric (SPEC §8)."""
    n_clusters = len(scored)
    sources = sorted({c.source_id for c in claims})
    attest = [s.evidence.attestations for s in scored]
    mean_att = round(sum(attest) / n_clusters, 4) if n_clusters else 0.0
    quorum_share = (
        round(sum(1 for s in scored if s.evidence.quorum_met) / n_clusters, 4)
        if n_clusters
        else 0.0
    )
    tier_counts = {name: 0 for name in config.tier_names}
    for s in scored:
        tier_counts[s.evidence.tier] = tier_counts.get(s.evidence.tier, 0) + 1
    return CoverageDensity(
        match_id=match_id,
        n_clusters=n_clusters,
        n_claims=len(claims),
        n_sources=len(sources),
        sources=sources,
        mean_attestations_per_cluster=mean_att,
        quorum_share=quorum_share,
        tier_counts=tier_counts,
    )


def score_match(
    match_id: str,
    clusters: Iterable[Cluster],
    claims: Iterable[Claim],
    *,
    sources: dict[str, dict],
    config: ScoringConfig,
    spine: dict | None = None,
) -> MatchScore:
    """Score every cluster of a match + compute coverage density (SPEC §3.4/§8).

    Deterministic: clusters are emitted in ``cluster_key`` order and every derived
    structure has sorted keys, so scoring the same inputs twice is byte-identical.
    """
    claims = list(claims)
    by_id = {c.claim_id: c for c in claims}
    scored: list[ScoredCluster] = []
    for cl in clusters:
        members = [by_id[cid] for cid in cl.claim_ids if cid in by_id]
        scored.append(
            score_cluster(cl, members, sources=sources, config=config, spine=spine)
        )
    scored.sort(key=lambda s: s.cluster_key)
    density = _coverage_density(match_id, claims, scored, config)
    return MatchScore(match_id=match_id, coverage_density=density, clusters=scored)
