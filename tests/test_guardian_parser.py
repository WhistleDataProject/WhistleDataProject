"""Guardian parser reproduces the fixture goldens byte-identically (SPEC §4/§10).

THE FIXTURES DEFINE CORRECTNESS (SPEC §4): the golden per-source ``guardian.jsonl`` is
the source of truth the parser must reproduce exactly.

fd537409 (England 4-2 Croatia) golden = the 8 incident-bearing key-events Guardian's own
curated ``article.keyEvents`` feed records: the full 9'/10'/12' penalty episode
(awarded -> missed-and-retaken -> scored) plus the five open-play goals (36, 42, 45+5,
47, 85). Goal minutes cross-check exactly against the independent BBC ``bbc.jsonl`` golden
and the ESPN keyEvents in the same fixture (12, 36, 42, 45+5, 47, 85).

Honesty note on VAR: Guardian's *captured* fd537409 text carries no "VAR" token — it
frames the 12' penalty retake as encroachment — so the parser honestly emits the episode
as ``penalty_*`` rather than fabricating a ``var_*`` claim the text can't support. The
VAR-mapping capability is proven directly against VAR-worded text in
``test_classify_maps_var_wording``.

fd537369 (Spain 0-0 Cape Verde) golden = empty: Guardian flagged no incident key-events
for the goalless match, a deliberate false-positive check that the parser does not
hallucinate.
"""

from pathlib import Path

import pytest

from wdp.claim import Claim, IncidentType, claims_to_jsonl, read_claims_jsonl
from wdp.parsers import guardian

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RETRIEVED_AT = "2026-07-17T19:20:00Z"


def _raw(match_id: str) -> str:
    return (FIXTURES / match_id / "raw" / "guardian.html").read_text(encoding="utf-8")


def _golden(match_id: str) -> str:
    return (FIXTURES / match_id / "golden" / "guardian.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_reproduces_golden_byte_identically(match_id):
    claims = guardian.parse(_raw(match_id), match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(claims) == _golden(match_id)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_parse_is_deterministic(match_id):
    raw = _raw(match_id)
    a = guardian.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    b = guardian.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(a) == claims_to_jsonl(b)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_golden_round_trips_through_model(match_id):
    path = FIXTURES / match_id / "golden" / "guardian.jsonl"
    claims = read_claims_jsonl(path)
    assert claims_to_jsonl(claims) == _golden(match_id)


def test_eventful_match_structure():
    claims = guardian.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 8
    assert all(isinstance(c, Claim) for c in claims)
    assert all(c.source_id == "guardian" for c in claims)
    assert all(c.archived_url is None and c.archive_status == "pending" for c in claims)
    assert all(c.entities is None for c in claims)
    # Chronological (period, minute, added).
    order = [(c.minute.period, c.minute.minute, c.minute.added) for c in claims]
    assert order == sorted(order)
    # Canonical live-blog URL derived from the article.
    assert claims[0].url == (
        "https://www.theguardian.com/football/live/2026/jun/17/"
        "england-v-croatia-world-cup-2026-live-updates"
    )


def test_penalty_episode_captured():
    """The 12' penalty episode is captured as the full 9'->10'->12' penalty sequence.

    Guardian is the richest source for this episode; it carries no VAR wording for this
    fixture, so the honest mapping is penalty_awarded / penalty_missed / penalty_scored.
    """
    claims = guardian.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    by_min = {(c.minute.minute, c.minute.added): c for c in claims}
    assert by_min[(9, 0)].incident_type == IncidentType.PENALTY_AWARDED
    assert by_min[(10, 0)].incident_type == IncidentType.PENALTY_MISSED
    assert by_min[(12, 0)].incident_type == IncidentType.PENALTY_SCORED
    assert "Kane" in by_min[(12, 0)].raw_text


def test_goal_minutes_cross_check_bbc_golden():
    """Guardian's goal/penalty-scored minutes agree with the independent BBC golden."""
    g = guardian.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    scored = {IncidentType.GOAL, IncidentType.PENALTY_SCORED}
    g_mins = {(c.minute.minute, c.minute.added) for c in g if c.incident_type in scored}
    bbc = read_claims_jsonl(FIXTURES / "fd537409" / "golden" / "bbc.jsonl")
    bbc_mins = {(c.minute.minute, c.minute.added) for c in bbc}
    assert g_mins == bbc_mins == {(12, 0), (36, 0), (42, 0), (45, 5), (47, 0), (85, 0)}


def test_quiet_match_is_empty():
    claims = guardian.parse(_raw("fd537369"), match_id="fd537369", retrieved_at=RETRIEVED_AT)
    assert claims == []
    assert _golden("fd537369") == ""


def test_classify_maps_var_wording():
    """Direct capability check: VAR-worded key-events map to the var_* vocabulary."""
    assert guardian.classify("VAR check for possible penalty", "") == IncidentType.VAR_CHECK_PENALTY
    assert (
        guardian.classify("Penalty given by VAR", "The referee overturns his decision, penalty!")
        == IncidentType.VAR_OVERTURN_PENALTY_AWARDED
    )
    assert (
        guardian.classify("Goal ruled out by VAR for offside", "")
        == IncidentType.VAR_OVERTURN_GOAL_DISALLOWED
    )
    assert guardian.classify("VAR check complete", "No change, the goal stands") == IncidentType.VAR_NO_CHANGE
