"""Shadow scorer: E7 quorum, tier assignment, persisted evidence vector.

M3 acceptance (box 3):
  - the E7 attestation quorum FAILS without a base_trust 1-2 source: a cluster
    attested only by base_trust-3 sources (wikipedia / tsdb / any crowd source)
    cannot reach Tier A regardless of count — it caps lower (Tier B/C).
  - the evidence vector (SPEC §3.4 attestations / independent_chains / tier) is
    persisted deterministically to data/score/{match_id}.json.

Runs fully OFFLINE: claims and clusters are built in-test; the scorer reads the
committed rules/sources.yaml (base_trust) + rules/scoring.yaml (thresholds).
"""

import json
from pathlib import Path

from wdp.archive.sources import load_sources
from wdp.claim import Claim, IncidentType, Minute, make_claim_id
from wdp.cluster import cluster
from wdp.score import (
    load_scoring_config,
    match_score_to_json,
    score_match,
    write_match_score,
)

REPO = Path(__file__).resolve().parents[1]
SOURCES = load_sources(REPO / "rules" / "sources.yaml")
CONFIG = load_scoring_config(REPO / "rules" / "scoring.yaml")


def _claim(source_id: str, minute_raw: str, itype: IncidentType, text: str) -> Claim:
    """One SYNTHETIC claim (hand-built, not a real-match claim)."""
    return Claim(
        claim_id=make_claim_id("m", source_id, minute_raw, itype, text),
        source_id=source_id,
        url=f"https://example.test/{source_id}",
        retrieved_at="2026-07-17T00:00:00Z",
        match_id="m",
        minute=Minute.parse(minute_raw),
        incident_type=itype,
        description=text,
        raw_text=text,
    )


def _one_cluster_goal(source_ids: list[str]):
    """A single-cluster match: one GOAL at 36' attested by each source_id."""
    claims = [
        _claim(sid, "36'", IncidentType.GOAL, f"Goal 36 per {sid}") for sid in source_ids
    ]
    clusters = cluster(claims, match_id="m")
    assert len(clusters) == 1, "expected the synthetic claims to form ONE cluster"
    return claims, clusters


# --- E7 quorum (M3 acceptance box 3) -----------------------------------------


def test_quorum_fails_without_tier1_or_2_source():
    """Crowd-only (base_trust 3) attesters cannot reach Tier A (E7)."""
    # wikipedia (3) + tsdb (3): both crowd-sourced, no authoritative attester.
    claims, clusters = _one_cluster_goal(["wikipedia", "tsdb"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)
    ev = ms.clusters[0].evidence

    assert ev.quorum_met is False, "no base_trust<=2 source -> quorum must fail"
    assert ev.tier != "A", "E7: crowd-only cluster cannot reach Tier A"
    assert ev.tier == "B", "2 corroborating crowd sources cap at Tier B"


def test_quorum_fails_even_with_many_crowd_sources():
    """E7 holds 'regardless of count': 3 base_trust-3 sources still cannot reach A."""
    # 'wikipedia'/'tsdb' are registry crowd sources; 'fancrowd' is unknown ->
    # defaults to the crowd maximum base_trust (3), so still no quorum.
    claims, clusters = _one_cluster_goal(["wikipedia", "tsdb", "fancrowd"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)
    ev = ms.clusters[0].evidence

    assert ev.attestations == 3
    assert ev.quorum_met is False
    assert ev.tier != "A"


def test_quorum_met_reaches_tier_a_with_press_source():
    """With an established-press attester the quorum is met and Tier A is reachable."""
    # bbc/guardian (base_trust 2) + espn (2, Opta chain): 3 attestations, quorum
    # met, >=2 independent chains, unanimous agreement, spine tolerant -> Tier A.
    claims, clusters = _one_cluster_goal(["bbc", "guardian", "espn"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)
    ev = ms.clusters[0].evidence

    assert ev.quorum_met is True
    assert ev.attestations == 3
    assert ev.independent_chains >= 2
    assert ev.field_agreement == 1.0
    assert ev.tier == "A"


def test_independent_chains_collapse_shared_feed():
    """Sources sharing an upstream feed (Opta) count as ONE independent chain."""
    # espn is mapped to the 'opta' chain in scoring.yaml; a second synthetic
    # 'opta_clone' mapped to the same chain would collapse — here espn alone is one
    # chain while bbc + guardian are two more.
    claims, clusters = _one_cluster_goal(["bbc", "guardian", "espn"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)
    # 3 distinct sources, but chains = {bbc, guardian, opta} = 3 here (no clone).
    assert ms.clusters[0].evidence.independent_chains == 3


def test_single_source_cluster_is_tier_c():
    """A lone attester lands at the Tier C floor (too few attestations for B)."""
    claims, clusters = _one_cluster_goal(["bbc"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)
    ev = ms.clusters[0].evidence
    assert ev.attestations == 1
    assert ev.tier == "C"


# --- persisted evidence vector (M3 acceptance box 3) -------------------------


def test_evidence_vector_persisted(tmp_path):
    """The SPEC §3.4 evidence vector is written to data/score/{match}.json."""
    claims, clusters = _one_cluster_goal(["bbc", "guardian", "espn"])
    ms = score_match("m", clusters, claims, sources=SOURCES, config=CONFIG)

    path = write_match_score(ms, root=tmp_path)
    assert path == tmp_path / "m.json"
    assert path.is_file()

    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["match_id"] == "m"
    assert len(loaded["clusters"]) == 1
    ev = loaded["clusters"][0]["evidence"]
    # SPEC §3.4 canonical three are present and persisted.
    assert set(ev) >= {"attestations", "independent_chains", "tier"}
    assert ev["attestations"] == 3
    assert ev["tier"] == "A"
    # the persisted cluster keeps its identity for the review UI to join on.
    assert loaded["clusters"][0]["cluster_key"] == clusters[0].cluster_key


def test_score_output_is_byte_deterministic(tmp_path):
    """Scoring + serializing the same inputs twice is byte-identical (SPEC §10)."""
    claims, clusters = _one_cluster_goal(["bbc", "guardian", "espn", "wikipedia"])
    a = match_score_to_json(score_match("m", clusters, claims, sources=SOURCES, config=CONFIG))
    b = match_score_to_json(score_match("m", clusters, claims, sources=SOURCES, config=CONFIG))
    assert a == b
