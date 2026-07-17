"""Canon core — build canonical incidents from decisions + immutable claims.

``wdp canon`` (M4 T4.7-T4.8) turns the human review record
(``data/decisions/{match_id}.yaml``, SPEC §3.5) plus the immutable claims
(``data/claims/{match}/claims.jsonl``, SPEC §3.2) into canonical **Incidents**
(SPEC §3.4). This module owns that transform.

Design (SPEC §3.4/§3.5, brief §6.3 E1):

- **Inputs are committed + deterministic.** Extraction drafts are non-deterministic
  and gitignored (``build/extract``); canon never reads them. Its only sources are
  the decisions file, the immutable claims, the alias registry, and the shadow
  scorer — all committed — so a rebuild is byte-reproducible (the T4.8 golden).
- **Only approvals become incidents.** ``incident_seq`` is assigned to ``approve``
  decisions only (``wdp.review.decisions``), so ``incident_id = inc_{match}_{seq:03d}``
  (SPEC §2) exists only for them. ``reject`` / ``dispute`` produce no incident.
- **Citations reference immutable claims only (E1).** Each cited claim is looked up
  in the loaded claim set; a citation whose ``claim_id`` is not an immutable claim
  is a hard error. ``supports`` is assigned at approval (``occurrence`` by default).
  ``citation_id`` is minted deterministically from ``incident_id | claim_id``,
  mirroring the ``clm_`` / ``inc_`` id scheme.
- **Participants are resolved via the alias registry** (``wdp.entities``). Teams that
  resolve carry their canonical id; names that do not resolve (players are paywall-
  blocked, E6) fall back to the raw name string rather than being dropped.
- **Assessments (SPEC §3.6) are read side-by-side, never aggregated** into an
  incident's fields; :func:`read_assessments` exposes them for display only.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import yaml
from pydantic import BaseModel

from wdp.claim import Claim
from wdp.cluster import cluster
from wdp.entities import EntityResolver
from wdp.review.decisions import Decision, DecisionMinute, DecisionParticipant
from wdp.score.core import Evidence, ScoringConfig, score_match

#: Default ``supports`` value assigned to a citation at approval (SPEC §3.4).
DEFAULT_SUPPORTS = "occurrence"
#: Role assigned to a cited claim the reviewer did not explicitly role (SPEC §3.3
#: ``citation.role`` vocabulary: primary | secondary | additional).
DEFAULT_CITATION_ROLE = "additional"


class CanonError(ValueError):
    """A decision could not be turned into a canonical incident (bad reference)."""


# --- models (SPEC §3.4) ------------------------------------------------------


class IncidentMinute(BaseModel):
    """SPEC §3.1 minute on an incident."""

    period: int
    minute: int
    added: int = 0


class Citation(BaseModel):
    """A derived link from an incident to one immutable claim (brief §6.3, E1)."""

    citation_id: str
    claim_id: str
    role: str  # primary | secondary | additional
    supports: str  # occurrence | attribution
    quote_or_locator: str


class IncidentParticipant(BaseModel):
    """A participant on an incident (SPEC §3.4).

    ``player`` / ``team`` carry the canonical id when the name resolved against the
    alias registry, else the raw name string (players are paywall-blocked, E6).
    """

    role: str
    player: str | None = None
    team: str | None = None
    citations: list[str] = []


class IncidentEvidence(BaseModel):
    """SPEC §3.4 ``evidence:`` block (shadow-mode, informational in v1)."""

    attestations: int
    independent_chains: int
    tier: str


class Incident(BaseModel):
    """Canonical incident, built from an approved decision (SPEC §3.4)."""

    incident_id: str
    match_id: str
    type: str
    minute: IncidentMinute
    var_involved: bool
    on_field_decision: str = ""
    final_decision: str = ""
    overturned: bool
    status: str  # candidate | approved | disputed | rejected
    approved_by: str  # auto | human
    ruleset_version: str | None = None
    evidence: IncidentEvidence
    participants: list[IncidentParticipant] = []
    citations: list[Citation] = []


class Assessment(BaseModel):
    """A source's after-the-fact assessment of an incident (SPEC §3.6).

    Never aggregated into statistics — displayed side by side (SPEC §3.6).
    """

    incident_id: str
    source_id: str
    verdict: str  # correct | incorrect | debatable
    quote_or_locator: str = ""
    url: str = ""


# --- id minting --------------------------------------------------------------


def incident_id(match_id: str, seq: int) -> str:
    """``inc_{match_id}_{seq:03d}`` (SPEC §2)."""
    return f"inc_{match_id}_{seq:03d}"


def citation_id(inc_id: str, claim_id: str) -> str:
    """Deterministic ``ct_`` id from ``incident_id | claim_id`` (mirrors ``clm_``)."""
    digest = hashlib.sha256(f"{inc_id}|{claim_id}".encode()).hexdigest()
    return f"ct_{digest[:16]}"


# --- derivations -------------------------------------------------------------


def _var_involved(itype: str) -> bool:
    return itype.startswith("var_")


def _overturned(itype: str) -> bool:
    """A VAR overturn changed the on-field call (SPEC §3.3 vocabulary)."""
    return itype.startswith("var_overturn_")


def _modal_type(members: list[Claim]) -> str:
    """Most common ``incident_type`` among a cluster's claims (fallback for type)."""
    counts = Counter(c.incident_type.value for c in members)
    return counts.most_common(1)[0][0]


def _modal_minute(members: list[Claim]) -> IncidentMinute:
    """Most common ``minute`` among a cluster's claims (fallback for minute)."""
    counts = Counter((m.minute.period, m.minute.minute, m.minute.added) for m in members)
    period, minute, added = counts.most_common(1)[0][0]
    return IncidentMinute(period=period, minute=minute, added=added)


def _resolve_participant(
    p: DecisionParticipant, resolver: EntityResolver
) -> tuple[str | None, str | None]:
    """(player, team) as canonical ids, falling back to the raw name (E6)."""
    team = None
    if p.team_name:
        r = resolver.resolve_team(p.team_name)
        team = str(r) if r else p.team_name
    player = None
    if p.player_name:
        r = resolver.resolve_player(p.player_name)
        player = str(r) if r else p.player_name
    return player, team


# --- build -------------------------------------------------------------------


def build_incidents(
    match_id: str,
    claims: list[Claim],
    decisions: list[Decision],
    *,
    evidence_by_cluster: dict[str, Evidence],
    resolver: EntityResolver,
) -> list[Incident]:
    """Build canonical incidents from approved decisions (SPEC §3.4).

    Re-clusters ``claims`` to map each decision's ``cluster_key`` back to its member
    ``claim_ids`` (decisions do not store them), then for every ``approve`` decision
    emits one :class:`Incident`. Citations reference only the immutable member claims
    (E1); ``evidence`` is the shadow scorer's vector for the cluster. Deterministic:
    incidents are returned sorted by ``incident_id`` and citations by ``claim_id``.
    """
    by_id = {c.claim_id: c for c in claims}
    clusters = cluster(claims, match_id=match_id)
    members_by_key = {cl.cluster_key: cl.claim_ids for cl in clusters}

    incidents: list[Incident] = []
    for d in decisions:
        if d.action != "approve" or d.incident_seq is None:
            continue  # only approvals become canonical incidents

        member_ids = members_by_key.get(d.cluster_key)
        if member_ids is None:
            raise CanonError(
                f"decision references unknown cluster_key {d.cluster_key!r} "
                f"(no such cluster in {match_id})"
            )
        members = [by_id[cid] for cid in member_ids]

        inc_id = incident_id(match_id, d.incident_seq)

        # Citations — one per immutable member claim (E1). A cited claim that is
        # not an immutable claim we loaded is a hard error.
        citations: list[Citation] = []
        for cid in sorted(member_ids):
            claim = by_id.get(cid)
            if claim is None:  # pragma: no cover - member_ids come from by_id
                raise CanonError(f"citation references non-existent claim {cid!r} (E1)")
            citations.append(
                Citation(
                    citation_id=citation_id(inc_id, cid),
                    claim_id=cid,
                    role=d.citation_roles.get(cid, DEFAULT_CITATION_ROLE),
                    supports=DEFAULT_SUPPORTS,
                    quote_or_locator=claim.raw_text or claim.description,
                )
            )
        for extra in d.citation_roles:
            if extra not in member_ids:
                raise CanonError(
                    f"decision {d.cluster_key!r} cites {extra!r}, not a claim in the "
                    f"cluster (citations must reference the incident's own claims, E1)"
                )
        citation_ids = [c.citation_id for c in citations]

        # Canonical content: reviewer overrides win, else cluster consensus.
        itype = d.overrides.type or _modal_type(members)
        minute = (
            IncidentMinute(**d.overrides.minute.model_dump())
            if isinstance(d.overrides.minute, DecisionMinute)
            else _modal_minute(members)
        )
        participants = [
            IncidentParticipant(
                role=p.role,
                player=(pid := _resolve_participant(p, resolver))[0],
                team=pid[1],
                citations=citation_ids,
            )
            for p in (d.overrides.participants or [])
        ]

        ev = evidence_by_cluster.get(d.cluster_key)
        if ev is None:
            raise CanonError(f"no evidence vector for cluster {d.cluster_key!r}")

        incidents.append(
            Incident(
                incident_id=inc_id,
                match_id=match_id,
                type=itype,
                minute=minute,
                var_involved=_var_involved(itype),
                overturned=_overturned(itype),
                status="approved",
                approved_by="human",
                evidence=IncidentEvidence(
                    attestations=ev.attestations,
                    independent_chains=ev.independent_chains,
                    tier=ev.tier,
                ),
                participants=participants,
                citations=citations,
            )
        )

    incidents.sort(key=lambda i: i.incident_id)
    return incidents


def build_match(
    match_id: str,
    claims: list[Claim],
    decisions: list[Decision],
    *,
    resolver: EntityResolver,
    sources: dict[str, dict],
    config: ScoringConfig,
    spine: dict | None = None,
) -> list[Incident]:
    """Shadow-score ``claims`` then build incidents from ``decisions`` (SPEC §3.4).

    Convenience over :func:`build_incidents`: runs the shadow scorer to produce the
    per-cluster evidence vectors an incident needs. Same clustering the scorer uses
    (deterministic), so cluster keys line up with the decisions file.
    """
    clusters = cluster(claims, match_id=match_id)
    match_score = score_match(
        match_id, clusters, claims, sources=sources, config=config, spine=spine
    )
    evidence_by_cluster = {sc.cluster_key: sc.evidence for sc in match_score.clusters}
    return build_incidents(
        match_id,
        claims,
        decisions,
        evidence_by_cluster=evidence_by_cluster,
        resolver=resolver,
    )


# --- serialization (SPEC §10 determinism) ------------------------------------


def incidents_to_yaml(incidents: list[Incident]) -> str:
    """Serialize incidents to deterministic YAML (incident_id-ordered)."""
    ordered = sorted(incidents, key=lambda i: i.incident_id)
    payload = [i.model_dump(mode="json") for i in ordered]
    return yaml.safe_dump(
        payload, sort_keys=True, allow_unicode=True, default_flow_style=False
    )


def read_incidents_yaml(path: str | Path) -> list[Incident]:
    """Read incidents from a YAML file (empty list when missing)."""
    p = Path(path)
    if not p.is_file():
        return []
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    return [Incident.model_validate(entry) for entry in data]


# --- assessments (SPEC §3.6, read side-by-side) ------------------------------


def assessments_path(
    match_id: str, root: str | Path = Path("data/assessments")
) -> Path:
    """``data/assessments/{match_id}.yaml`` (SPEC §1 layout)."""
    return Path(root) / f"{match_id}.yaml"


def read_assessments(
    match_id: str, root: str | Path = Path("data/assessments")
) -> list[Assessment]:
    """Read a match's assessments (empty list when the file does not exist)."""
    path = assessments_path(match_id, root)
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    return [Assessment.model_validate(entry) for entry in data]
