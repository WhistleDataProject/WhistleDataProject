"""Review-UI data assembly (SPEC §7, PLAN A6).

Gathers everything the queue view needs for one match — candidate clusters with
their shadow tier, and each cluster's claims with quotes, source badges, and
archive links — from the committed ``data/`` tree, falling back to the golden
fixture (SPEC §4) so the UI is exercisable offline against a fixture match.

Clusters and shadow scores are *derived* (pure functions of claims), so when the
committed ``data/clusters`` / ``data/score`` files are absent this recomputes them
in-process via :mod:`wdp.cluster` + :mod:`wdp.score` — the same functions ``wdp
cluster`` persists. The assembled :class:`ReviewMatch` is what the minimal DuckDB
loader (:mod:`wdp.review.db`, PLAN A6) ingests.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from wdp.archive.sources import load_sources
from wdp.claim import Claim, read_claims_jsonl
from wdp.cluster import cluster
from wdp.cluster.core import Cluster
from wdp.score import load_scoring_config, score_match
from wdp.score.core import MatchScore

REPO_ROOT = Path(__file__).resolve().parents[2]
CLAIMS_DIR = REPO_ROOT / "data" / "claims"
FIXTURES_DIR = REPO_ROOT / "fixtures"
SPINE_DIR = REPO_ROOT / "data" / "spine"
SOURCES_FILE = REPO_ROOT / "rules" / "sources.yaml"
SCORING_FILE = REPO_ROOT / "rules" / "scoring.yaml"

#: Queue order: least-certain tier FIRST (SPEC §7 "clusters ordered by tier, C
#: first") — the human's attention goes where corroboration is weakest.
TIER_ORDER = {"C": 0, "B": 1, "A": 2}


class ReviewClaim(BaseModel):
    """One claim as the queue renders it (quote + source badge + archive link)."""

    claim_id: str
    source_id: str
    base_trust: int
    period: int
    minute: int
    added: int
    incident_type: str
    quote: str  # raw_text (the source's own words), the reviewable quote
    description: str
    url: str
    archived_url: str | None
    archive_status: str

    @property
    def minute_label(self) -> str:
        return f"{self.minute}+{self.added}'" if self.added else f"{self.minute}'"

    @property
    def archive_link(self) -> str | None:
        """Prefer the immutable archived snapshot; fall back to the live URL."""
        return self.archived_url or self.url or None


class ReviewCluster(BaseModel):
    """A candidate incident row in the queue, with its shadow tier."""

    cluster_key: str
    type_group: str
    period: int
    anchor_minute: int
    minute_bucket: str
    tier: str
    attestations: int
    quorum_met: bool
    claims: list[ReviewClaim]

    @property
    def tier_rank(self) -> int:
        return TIER_ORDER.get(self.tier, 99)


class RosterPlayer(BaseModel):
    """A selectable player for the participant dropdowns (from spine lineups)."""

    id: str
    name: str
    team_name: str


class ReviewMatch(BaseModel):
    """Everything the queue + draft editor need for one match."""

    match_id: str
    home_team: str
    away_team: str
    clusters: list[ReviewCluster]
    roster: list[RosterPlayer] = []  # spine lineups+bench, both teams (SPEC §7)

    def cluster(self, cluster_key: str) -> ReviewCluster | None:
        return next((c for c in self.clusters if c.cluster_key == cluster_key), None)


def _roster_from_spine(spine: dict | None) -> list[RosterPlayer]:
    """Players from both teams' lineup+bench (empty until spine lineups populate)."""
    if not spine:
        return []
    players: list[RosterPlayer] = []
    for key in ("home_team", "away_team"):
        team = spine.get(key) or {}
        team_name = team.get("name", "")
        for group in ("lineup", "bench"):
            for p in team.get(group) or []:
                pid = p.get("fd_id") or p.get("id") or p.get("player_id")
                name = p.get("name") or p.get("player_name") or ""
                if name:
                    players.append(
                        RosterPlayer(id=str(pid) if pid else name, name=name, team_name=team_name)
                    )
    return players


def cluster_defaults(rc: ReviewCluster) -> dict:
    """Editor prefill for a cluster: the majority type + minute across its claims."""
    from collections import Counter

    if not rc.claims:
        return {"type": rc.type_group, "period": rc.period, "minute": rc.anchor_minute, "added": 0}
    type_ = Counter(c.incident_type for c in rc.claims).most_common(1)[0][0]
    eff = Counter((c.period, c.minute, c.added) for c in rc.claims).most_common(1)[0][0]
    return {"type": type_, "period": eff[0], "minute": eff[1], "added": eff[2]}


def _review_claim(c: Claim, base_trust: int) -> ReviewClaim:
    return ReviewClaim(
        claim_id=c.claim_id,
        source_id=c.source_id,
        base_trust=base_trust,
        period=c.minute.period,
        minute=c.minute.minute,
        added=c.minute.added,
        incident_type=c.incident_type.value,
        quote=c.raw_text.strip(),
        description=c.description.strip(),
        url=c.url,
        archived_url=c.archived_url,
        archive_status=c.archive_status,
    )


def build_review_match(
    match_id: str,
    claims: list[Claim],
    clusters: list[Cluster],
    match_score: MatchScore,
    *,
    sources: dict[str, dict],
    spine: dict | None,
) -> ReviewMatch:
    """Assemble a :class:`ReviewMatch`, tier-ordered (C first), from parts."""
    by_id = {c.claim_id: c for c in claims}
    tier_by_key = {sc.cluster_key: sc.evidence for sc in match_score.clusters}

    def base_trust(source_id: str) -> int:
        return int(sources.get(source_id, {}).get("base_trust", 3))

    review_clusters: list[ReviewCluster] = []
    for cl in clusters:
        ev = tier_by_key.get(cl.cluster_key)
        members = [
            _review_claim(by_id[cid], base_trust(by_id[cid].source_id))
            for cid in cl.claim_ids
            if cid in by_id
        ]
        # Claims sorted authority-first (base_trust asc), then by minute, for a
        # stable, reviewer-friendly order inside each cluster.
        members.sort(key=lambda m: (m.base_trust, m.period, m.minute, m.claim_id))
        review_clusters.append(
            ReviewCluster(
                cluster_key=cl.cluster_key,
                type_group=cl.type_group,
                period=cl.period,
                anchor_minute=cl.anchor_minute,
                minute_bucket=cl.minute_bucket,
                tier=ev.tier if ev else "C",
                attestations=ev.attestations if ev else len(members),
                quorum_met=ev.quorum_met if ev else False,
                claims=members,
            )
        )

    # Tier C first (SPEC §7); ties broken by (period, minute, cluster_key) so the
    # queue is deterministic.
    review_clusters.sort(
        key=lambda rc: (rc.tier_rank, rc.period, rc.anchor_minute, rc.cluster_key)
    )

    home = (spine or {}).get("home_team", {}).get("name", match_id)
    away = (spine or {}).get("away_team", {}).get("name", "")
    return ReviewMatch(
        match_id=match_id,
        home_team=home,
        away_team=away,
        clusters=review_clusters,
        roster=_roster_from_spine(spine),
    )


def _load_claims(match_id: str, claims_dir: Path, fixtures_dir: Path) -> list[Claim]:
    merged = claims_dir / match_id / "claims.jsonl"
    if merged.is_file():
        claims = read_claims_jsonl(merged)
        if claims:
            return claims
    golden = fixtures_dir / match_id / "golden" / "claims.jsonl"
    if golden.is_file():
        return read_claims_jsonl(golden)
    return []


def _load_spine(match_id: str, spine_dir: Path) -> dict | None:
    import json

    path = spine_dir / f"{match_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def load_review_match(
    match_id: str,
    *,
    claims_dir: Path = CLAIMS_DIR,
    fixtures_dir: Path = FIXTURES_DIR,
    spine_dir: Path = SPINE_DIR,
    sources_file: Path = SOURCES_FILE,
    scoring_file: Path = SCORING_FILE,
) -> ReviewMatch:
    """Load + assemble a match for the review UI (recomputing clusters/score)."""
    claims = _load_claims(match_id, claims_dir, fixtures_dir)
    sources = load_sources(sources_file)
    spine = _load_spine(match_id, spine_dir)
    if not claims:
        return ReviewMatch(
            match_id=match_id,
            home_team=(spine or {}).get("home_team", {}).get("name", match_id),
            away_team=(spine or {}).get("away_team", {}).get("name", ""),
            clusters=[],
        )
    clusters = cluster(claims, match_id=match_id)
    config = load_scoring_config(scoring_file)
    match_score = score_match(
        match_id, clusters, claims, sources=sources, config=config, spine=spine
    )
    return build_review_match(
        match_id, claims, clusters, match_score, sources=sources, spine=spine
    )
