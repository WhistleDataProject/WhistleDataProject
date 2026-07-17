"""Coverage density per match (M3 acceptance box 4).

Coverage density says how well corroborated a match's incidents are: how many
sources cover it, how many attestations the average candidate incident carries,
what share of candidates clear the E7 quorum, and the tier distribution
(SPEC §8 build export ``coverage_density``). It is emitted PER MATCH.

Uses the real committed fixture ``fd537409`` (golden claims + spine) plus a small
synthetic single-match check. Fully OFFLINE.
"""

import json
from pathlib import Path

from wdp.archive.sources import load_sources
from wdp.claim import Claim, IncidentType, Minute, make_claim_id, read_claims_jsonl
from wdp.cluster import cluster
from wdp.score import load_scoring_config, score_match, write_match_score

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "fixtures"
SOURCES = load_sources(REPO / "rules" / "sources.yaml")
CONFIG = load_scoring_config(REPO / "rules" / "scoring.yaml")


def _score_fixture(match_id: str):
    claims = read_claims_jsonl(FIXTURES / match_id / "golden" / "claims.jsonl")
    clusters = cluster(claims, match_id=match_id)
    spine_path = REPO / "data" / "spine" / f"{match_id}.json"
    spine = json.loads(spine_path.read_text()) if spine_path.is_file() else None
    return claims, clusters, score_match(
        match_id, clusters, claims, sources=SOURCES, config=CONFIG, spine=spine
    )


# --- density emitted per match (M3 acceptance box 4) -------------------------


def test_density_emitted_per_match():
    """A coverage-density metric is emitted for the match, with coherent fields."""
    claims, clusters, ms = _score_fixture("fd537409")
    cd = ms.coverage_density

    assert cd.match_id == "fd537409"
    assert cd.n_clusters == len(clusters) > 0
    assert cd.n_claims == len(claims) > 0
    # the fixture is attested by the press + crowd sources.
    assert cd.n_sources == len(cd.sources)
    assert {"bbc", "guardian", "espn", "wikipedia", "tsdb"} <= set(cd.sources)
    # mean attestations per candidate incident is a positive average.
    assert cd.mean_attestations_per_cluster >= 1.0
    # quorum share is a fraction; this match has press attesters, so > 0.
    assert 0.0 < cd.quorum_share <= 1.0
    # every cluster is tiered, and the counts partition the clusters.
    assert set(cd.tier_counts) == {"A", "B", "C"}
    assert sum(cd.tier_counts.values()) == cd.n_clusters


def test_density_persisted_per_match(tmp_path):
    """The per-match density is written into data/score/{match_id}.json."""
    _claims, _clusters, ms = _score_fixture("fd537409")
    path = write_match_score(ms, root=tmp_path)

    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert path == tmp_path / "fd537409.json"
    cd = loaded["coverage_density"]
    assert cd["match_id"] == "fd537409"
    assert cd["n_clusters"] == ms.coverage_density.n_clusters
    assert "quorum_share" in cd
    assert "mean_attestations_per_cluster" in cd
    assert "tier_counts" in cd


def test_density_is_per_match_distinct():
    """Two different matches yield their own coverage-density records."""
    _c1, _cl1, ms1 = _score_fixture("fd537409")
    _c2, _cl2, ms2 = _score_fixture("fd537369")
    assert ms1.coverage_density.match_id == "fd537409"
    assert ms2.coverage_density.match_id == "fd537369"
    # each is computed independently from its own claim set.
    assert ms1.coverage_density.n_claims != 0
    assert ms2.coverage_density.n_claims != 0


def test_density_on_synthetic_single_cluster():
    """A crowd-only single-cluster match reports quorum_share 0.0 (E7)."""
    claims = [
        Claim(
            claim_id=make_claim_id("syn", sid, "36'", IncidentType.GOAL, sid),
            source_id=sid,
            url="https://example.test",
            retrieved_at="2026-07-17T00:00:00Z",
            match_id="syn",
            minute=Minute.parse("36'"),
            incident_type=IncidentType.GOAL,
            description=sid,
            raw_text=sid,
        )
        for sid in ("wikipedia", "tsdb")
    ]
    clusters = cluster(claims, match_id="syn")
    ms = score_match("syn", clusters, claims, sources=SOURCES, config=CONFIG)
    cd = ms.coverage_density
    assert cd.n_clusters == 1
    assert cd.quorum_share == 0.0  # no base_trust<=2 attester anywhere
    assert cd.tier_counts["A"] == 0
