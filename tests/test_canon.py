"""Canon — canonical incidents from decisions + immutable claims (SPEC §3.4, M4 box 5).

Acceptance (S18, T4.7-T4.8):
- the two golden fixtures reproduce their committed ``golden/incidents.yaml``;
- citations reference immutable claims only (E1) — every cited ``claim_id`` is one
  of the match's immutable claims, and canon never mutates a claim.

HONESTY: the golden ``fixtures/<match>/golden/{decisions,incidents}.yaml`` files are
AGENT-GENERATED and PROVISIONAL pending Thomas's hand-verification (same status as
golden clusters.yaml). Offline (SPEC §10): everything is built from committed
fixtures + rules; no network, no extraction providers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from wdp.archive.sources import load_sources
from wdp.canon import (
    Assessment,
    CanonError,
    build_match,
    citation_id,
    incident_id,
    incidents_to_yaml,
    read_assessments,
    read_incidents_yaml,
)
from wdp.claim import read_claims_jsonl
from wdp.entities import EntityResolver
from wdp.review.decisions import Decision, read_decisions_file
from wdp.score import load_scoring_config

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
GOLDEN_MATCHES = ["fd537409", "fd537369"]


def _inputs(match_id: str):
    golden = FIXTURES / match_id / "golden"
    claims = read_claims_jsonl(golden / "claims.jsonl")
    decisions = read_decisions_file(golden / "decisions.yaml")
    resolver = EntityResolver.load(ROOT / "data" / "aliases.yaml")
    sources = load_sources(ROOT / "rules" / "sources.yaml")
    config = load_scoring_config(ROOT / "rules" / "scoring.yaml")
    spine_path = ROOT / "data" / "spine" / f"{match_id}.json"
    spine = None
    if spine_path.is_file():
        import json

        spine = json.loads(spine_path.read_text())
    return claims, decisions, resolver, sources, config, spine


def _build(match_id: str):
    claims, decisions, resolver, sources, config, spine = _inputs(match_id)
    incidents = build_match(
        match_id, claims, decisions,
        resolver=resolver, sources=sources, config=config, spine=spine,
    )
    return claims, decisions, incidents


# --- golden reproduction (M4 box 5, acceptance) ------------------------------


@pytest.mark.parametrize("match_id", GOLDEN_MATCHES)
def test_fixtures_reproduce_golden_incidents(match_id):
    _, _, incidents = _build(match_id)
    golden = read_incidents_yaml(FIXTURES / match_id / "golden" / "incidents.yaml")
    assert incidents == golden, f"{match_id}: canon rebuild diverged from golden"
    assert incidents, "golden should contain at least one incident"


@pytest.mark.parametrize("match_id", GOLDEN_MATCHES)
def test_canon_rebuild_is_deterministic(match_id):
    _, _, first = _build(match_id)
    _, _, second = _build(match_id)
    assert incidents_to_yaml(first) == incidents_to_yaml(second)


# --- E1: citations reference immutable claims only ---------------------------


@pytest.mark.parametrize("match_id", GOLDEN_MATCHES)
def test_citations_reference_immutable_claims_only(match_id):
    claims, _, incidents = _build(match_id)
    claim_ids = {c.claim_id for c in claims}
    for inc in incidents:
        assert inc.citations, f"{inc.incident_id} has no citations"
        for cite in inc.citations:
            assert cite.claim_id in claim_ids, (
                f"{inc.incident_id} cites {cite.claim_id}, not an immutable claim (E1)"
            )
            # citation_id is derived deterministically from the incident + claim.
            assert cite.citation_id == citation_id(inc.incident_id, cite.claim_id)
        # A participant only points at citations the incident actually carries.
        own = {c.citation_id for c in inc.citations}
        for p in inc.participants:
            assert set(p.citations) <= own


@pytest.mark.parametrize("match_id", GOLDEN_MATCHES)
def test_canon_does_not_mutate_claims(match_id):
    claims, decisions, resolver, sources, config, spine = _inputs(match_id)
    before = [c.model_copy(deep=True) for c in claims]
    build_match(match_id, claims, decisions,
                resolver=resolver, sources=sources, config=config, spine=spine)
    assert claims == before  # canon reads claims, never writes them (E1)


# --- incident identity + status derivation -----------------------------------


@pytest.mark.parametrize("match_id", GOLDEN_MATCHES)
def test_only_approvals_become_incidents(match_id):
    _, decisions, incidents = _build(match_id)
    approvals = [d for d in decisions if d.action == "approve"]
    assert len(incidents) == len(approvals)
    # incident_id is minted from the recorded incident_seq (SPEC §2), not renumbered.
    expected = {incident_id(match_id, d.incident_seq) for d in approvals}
    assert {i.incident_id for i in incidents} == expected
    for inc in incidents:
        assert inc.status == "approved"
        assert inc.approved_by == "human"
        assert inc.ruleset_version is None


def test_reject_and_dispute_yield_no_incident():
    match_id = "fd537409"
    claims, decisions, resolver, sources, config, spine = _inputs(match_id)
    non_approvals = [d for d in decisions if d.action in ("reject", "dispute")]
    assert non_approvals, "fixture should exercise reject + dispute"
    only_non = build_match(match_id, claims, non_approvals,
                           resolver=resolver, sources=sources, config=config, spine=spine)
    assert only_non == []


def test_var_and_overturn_flags_track_type():
    # No var_* incidents in the quiet fixtures, so assert the derivation directly.
    match_id = "fd537409"
    _, _, incidents = _build(match_id)
    for inc in incidents:
        assert inc.var_involved is inc.type.startswith("var_")
        assert inc.overturned is inc.type.startswith("var_overturn_")


# --- error surfaces ----------------------------------------------------------


def test_unknown_cluster_key_raises():
    match_id = "fd537409"
    claims, _, resolver, sources, config, spine = _inputs(match_id)
    bogus = [Decision(cluster_key="deadbeef", action="approve", incident_seq=1)]
    with pytest.raises(CanonError):
        build_match(match_id, claims, bogus,
                    resolver=resolver, sources=sources, config=config, spine=spine)


def test_citation_of_foreign_claim_raises():
    match_id = "fd537409"
    claims, decisions, resolver, sources, config, spine = _inputs(match_id)
    approve = next(d for d in decisions if d.action == "approve")
    tampered = approve.model_copy(deep=True)
    tampered.citation_roles = {**tampered.citation_roles, "clm_notinthiscluster": "primary"}
    with pytest.raises(CanonError):
        build_match(match_id, claims, [tampered],
                    resolver=resolver, sources=sources, config=config, spine=spine)


# --- assessments (SPEC §3.6, read side-by-side) ------------------------------


def test_read_assessments_missing_is_empty(tmp_path):
    assert read_assessments("fd537409", tmp_path) == []


def test_read_assessments_parses_side_by_side(tmp_path):
    (tmp_path / "fd537409.yaml").write_text(
        "- incident_id: inc_fd537409_001\n"
        "  source_id: espn_var_review\n"
        "  verdict: correct\n"
        "  quote_or_locator: 'clear penalty'\n"
        "  url: https://example.test/a\n"
    )
    got = read_assessments("fd537409", tmp_path)
    assert got == [
        Assessment(
            incident_id="inc_fd537409_001",
            source_id="espn_var_review",
            verdict="correct",
            quote_or_locator="clear penalty",
            url="https://example.test/a",
        )
    ]
