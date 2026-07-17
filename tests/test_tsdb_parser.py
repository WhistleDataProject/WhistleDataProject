"""TheSportsDB parser reproduces the fixture goldens byte-identically (SPEC §4/§10).

THE FIXTURES DEFINE CORRECTNESS (SPEC §4): the golden per-source ``tsdb.jsonl`` is the source
of truth the parser must reproduce exactly.

HONESTY NOTE: these ``tsdb.jsonl`` goldens are AGENT-GENERATED (produced by running this parser
over the archived timeline JSON and cross-checking against the independent bbc/espn/guardian
goldens). Thomas must hand-verify them against the raw before any final statistics — this issue
is ``human``-labelled for that reason. tsdb is a supplementary tier-3 attester (SPEC §4): its
timeline is deliberately treated as-is, incompleteness and all.

fd537409 (England 4-2 Croatia) golden = the 5 goals tsdb's timeline records: Kane 12' (penalty),
Baturina 36', Kane 42', Musa 45' and Bellingham 47'. Two honest supplementary-source quirks are
preserved verbatim: tsdb records no stoppage offset (the 45'+5 goal is stamped minute 45), and
its goal list is incomplete (Rashford's 85' goal is absent). The goals it *does* record agree
on minute with the richer sources.

fd537369 (Spain 0-0 Cape Verde) golden = 5 non-goal incidents tsdb records for the goalless
match: one yellow card (16') and four substitutions (61', 61', 61', 71'). The three 61'
substitutions share a minute and are ordered by the content-derived claim_id tiebreak
(deterministic, independent of list order).
"""

from pathlib import Path

import pytest

from wdp.claim import Claim, IncidentType, claims_to_jsonl, read_claims_jsonl
from wdp.parsers import tsdb

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RETRIEVED_AT = "2026-07-17T19:20:00Z"


def _raw(match_id: str) -> str:
    return (FIXTURES / match_id / "raw" / "tsdb.json").read_text(encoding="utf-8")


def _golden(match_id: str) -> str:
    return (FIXTURES / match_id / "golden" / "tsdb.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_reproduces_golden_byte_identically(match_id):
    claims = tsdb.parse(_raw(match_id), match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(claims) == _golden(match_id)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_parse_is_deterministic(match_id):
    raw = _raw(match_id)
    a = tsdb.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    b = tsdb.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(a) == claims_to_jsonl(b)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_golden_round_trips_through_model(match_id):
    path = FIXTURES / match_id / "golden" / "tsdb.jsonl"
    claims = read_claims_jsonl(path)
    assert claims_to_jsonl(claims) == _golden(match_id)


def test_goal_match_structure():
    claims = tsdb.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 5
    assert all(isinstance(c, Claim) for c in claims)
    assert all(c.source_id == "tsdb" for c in claims)
    assert all(c.archived_url is None and c.archive_status == "pending" for c in claims)
    # Chronological order (period, minute, added).
    order = [(c.minute.period, c.minute.minute, c.minute.added) for c in claims]
    assert order == sorted(order)
    # The 12' incident is the scored penalty (Kane).
    pen = claims[0]
    assert pen.incident_type == IncidentType.PENALTY_SCORED
    assert pen.minute.minute == 12 and pen.minute.added == 0
    assert "Kane" in pen.raw_text
    # Public TheSportsDB event URL derived from the timeline entries.
    assert pen.url == "https://www.thesportsdb.com/event/2391743"


def test_goal_minutes_cross_check_bbc_golden():
    """tsdb's recorded goal minutes are a subset of the richer BBC golden (supplementary)."""
    t = tsdb.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    scored = {IncidentType.GOAL, IncidentType.PENALTY_SCORED}
    t_mins = {(c.minute.minute) for c in t if c.incident_type in scored}
    bbc = read_claims_jsonl(FIXTURES / "fd537409" / "golden" / "bbc.jsonl")
    bbc_mins = {c.minute.minute for c in bbc}
    # tsdb records 12,36,42,45,47 (no stoppage offset, and misses the 85' goal).
    assert t_mins == {12, 36, 42, 45, 47}
    assert t_mins.issubset(bbc_mins | {45})  # 45 is bbc's 45+5 without the offset


def test_quiet_match_has_cards_and_subs():
    claims = tsdb.parse(_raw("fd537369"), match_id="fd537369", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 5
    types = sorted(c.incident_type.value for c in claims)
    assert types == ["card_yellow", "substitution", "substitution", "substitution", "substitution"]


def test_classify_vocabulary():
    """Direct capability check of the (strTimeline, strTimelineDetail) -> type mapper."""
    assert tsdb._classify("Goal", "Penalty") == IncidentType.PENALTY_SCORED
    assert tsdb._classify("Goal", "Normal Goal") == IncidentType.GOAL
    assert tsdb._classify("Goal", "Own Goal") == IncidentType.GOAL
    assert tsdb._classify("Card", "Yellow Card") == IncidentType.CARD_YELLOW
    assert tsdb._classify("Card", "Red Card") == IncidentType.CARD_RED
    assert tsdb._classify("Card", "Second Yellow card") == IncidentType.CARD_SECOND_YELLOW
    assert tsdb._classify("subst", "Substitution 1") == IncidentType.SUBSTITUTION
    # Unmappable / non-incident entries are skipped, not guessed.
    assert tsdb._classify("Var", "") is None
    assert tsdb._classify("Card", "") is None
