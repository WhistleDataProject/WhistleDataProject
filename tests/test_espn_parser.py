"""ESPN parser reproduces the fixture goldens byte-identically (SPEC §4/§10).

THE FIXTURES DEFINE CORRECTNESS (SPEC §4): the golden per-source ``espn.jsonl`` is the
source of truth the parser must reproduce exactly.

fd537409 (England 4-2 Croatia) golden = the 16 incident-bearing plays ESPN's structured
``keyEvents`` feed records: the 12' scored penalty, the five open-play goals (36, 42,
45+5, 47, 85) and ten substitutions. The scoring minutes cross-check exactly against the
independent BBC ``bbc.jsonl`` and Guardian ``guardian.jsonl`` goldens in the same fixture.

fd537369 (Spain 0-0 Cape Verde) golden = 11 plays: two yellow cards (16', 90+3') and nine
substitutions, no goals — a quiet-match check that mapping is faithful and goalless.

ESPN's keyEvents feed carries no VAR-typed play, so the parser (honestly) emits none; the
VAR narrative for these matches lives in the Guardian minute-by-minute.
"""

from pathlib import Path

import pytest

from wdp.claim import Claim, IncidentType, claims_to_jsonl, read_claims_jsonl
from wdp.parsers import espn

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RETRIEVED_AT = "2026-07-17T19:20:00Z"


def _raw(match_id: str) -> str:
    return (FIXTURES / match_id / "raw" / "espn.json").read_text(encoding="utf-8")


def _golden(match_id: str) -> str:
    return (FIXTURES / match_id / "golden" / "espn.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_reproduces_golden_byte_identically(match_id):
    claims = espn.parse(_raw(match_id), match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(claims) == _golden(match_id)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_parse_is_deterministic(match_id):
    raw = _raw(match_id)
    a = espn.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    b = espn.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(a) == claims_to_jsonl(b)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_golden_round_trips_through_model(match_id):
    path = FIXTURES / match_id / "golden" / "espn.jsonl"
    claims = read_claims_jsonl(path)
    assert claims_to_jsonl(claims) == _golden(match_id)


def test_eventful_match_structure():
    claims = espn.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 16
    assert all(isinstance(c, Claim) for c in claims)
    assert all(c.source_id == "espn" for c in claims)
    assert all(c.archived_url is None and c.archive_status == "pending" for c in claims)
    # Chronological order (period, minute, added).
    order = [(c.minute.period, c.minute.minute, c.minute.added) for c in claims]
    assert order == sorted(order)
    # The 12' incident is the scored penalty (converts the penalty).
    pen = claims[0]
    assert pen.incident_type == IncidentType.PENALTY_SCORED
    assert pen.minute.period == 1 and pen.minute.minute == 12
    assert "Kane" in pen.raw_text
    # ESPN's own commentary URL.
    assert pen.url == "https://www.espn.com/soccer/commentary/_/gameId/760437"


def test_scoring_minutes_cross_check_bbc_golden():
    e = espn.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    scored = {IncidentType.GOAL, IncidentType.PENALTY_SCORED}
    e_mins = {(c.minute.minute, c.minute.added) for c in e if c.incident_type in scored}
    bbc = read_claims_jsonl(FIXTURES / "fd537409" / "golden" / "bbc.jsonl")
    bbc_mins = {(c.minute.minute, c.minute.added) for c in bbc}
    assert e_mins == bbc_mins == {(12, 0), (36, 0), (42, 0), (45, 5), (47, 0), (85, 0)}


def test_quiet_match_cards_and_subs():
    claims = espn.parse(_raw("fd537369"), match_id="fd537369", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 11
    types = [c.incident_type for c in claims]
    assert types.count(IncidentType.CARD_YELLOW) == 2
    assert types.count(IncidentType.SUBSTITUTION) == 9
    # No phantom goals/penalties in a 0-0.
    assert not any(
        c.incident_type in {IncidentType.GOAL, IncidentType.PENALTY_SCORED} for c in claims
    )


def test_non_incident_plays_skipped():
    """Kickoff / delays / half boundaries never become claims."""
    claims = espn.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    assert all(
        c.incident_type
        in {
            IncidentType.GOAL,
            IncidentType.PENALTY_SCORED,
            IncidentType.SUBSTITUTION,
        }
        for c in claims
    )


def test_map_incident_type_unit():
    assert espn._map_incident_type("penalty---scored") == IncidentType.PENALTY_SCORED
    assert espn._map_incident_type("goal---header") == IncidentType.GOAL
    assert espn._map_incident_type("own-goal") == IncidentType.GOAL
    assert espn._map_incident_type("yellow-card") == IncidentType.CARD_YELLOW
    assert espn._map_incident_type("red-card") == IncidentType.CARD_RED
    assert espn._map_incident_type("kickoff") is None
    assert espn._map_incident_type("start-delay") is None
    assert espn._map_incident_type("") is None
