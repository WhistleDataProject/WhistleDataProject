"""Wikipedia parser reproduces the fixture goldens byte-identically (SPEC §4/§10).

THE FIXTURES DEFINE CORRECTNESS (SPEC §4): the golden per-source ``wikipedia.jsonl`` is the
source of truth the parser must reproduce exactly.

HONESTY NOTE: these ``wikipedia.jsonl`` goldens are AGENT-GENERATED (produced by running this
parser over the archived Parsoid HTML and cross-checking goal minutes against the independent
bbc/espn/guardian goldens). Thomas must hand-verify them against the raw pages before any
final statistics — this issue is ``human``-labelled for that reason.

fd537409 (England 4-2 Croatia) golden = the 6 goals Wikipedia's ``{{Football box}}`` scorer
summary records for the ENG-vs-CRO match: Kane 12' pen. + Kane 42', Bellingham 47', Rashford
85' (England) and Baturina 36', Musa 45+5' (Croatia). Those goal minutes cross-check exactly
against the independent BBC/ESPN/Guardian goldens (12, 36, 42, 45+5, 47, 85). The parser
selects the right match out of the multi-match stage article by home/away TLA from the spine.

fd537369 (Spain 0-0 Cape Verde) golden = empty: the football box lists no goals for the
goalless match — a deliberate false-positive check that the parser does not hallucinate, and
that it does not leak goals from the *other* matches in the same Group H article.
"""

from pathlib import Path

import pytest

from wdp.claim import Claim, IncidentType, claims_to_jsonl, read_claims_jsonl
from wdp.parsers import wikipedia

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
RETRIEVED_AT = "2026-07-17T19:20:00Z"


def _raw(match_id: str) -> str:
    return (FIXTURES / match_id / "raw" / "wikipedia.html").read_text(encoding="utf-8")


def _golden(match_id: str) -> str:
    return (FIXTURES / match_id / "golden" / "wikipedia.jsonl").read_text(encoding="utf-8")


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_reproduces_golden_byte_identically(match_id):
    claims = wikipedia.parse(_raw(match_id), match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(claims) == _golden(match_id)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_parse_is_deterministic(match_id):
    raw = _raw(match_id)
    a = wikipedia.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    b = wikipedia.parse(raw, match_id=match_id, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(a) == claims_to_jsonl(b)


@pytest.mark.parametrize("match_id", ["fd537409", "fd537369"])
def test_golden_round_trips_through_model(match_id):
    path = FIXTURES / match_id / "golden" / "wikipedia.jsonl"
    claims = read_claims_jsonl(path)
    assert claims_to_jsonl(claims) == _golden(match_id)


def test_eventful_match_structure():
    claims = wikipedia.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    assert len(claims) == 6
    assert all(isinstance(c, Claim) for c in claims)
    assert all(c.source_id == "wikipedia" for c in claims)
    assert all(c.archived_url is None and c.archive_status == "pending" for c in claims)
    assert all(c.entities is None for c in claims)
    # Chronological order (period, minute, added).
    order = [(c.minute.period, c.minute.minute, c.minute.added) for c in claims]
    assert order == sorted(order)
    # The 12' incident is the scored penalty (Kane).
    pen = claims[0]
    assert pen.incident_type == IncidentType.PENALTY_SCORED
    assert pen.minute.period == 1 and pen.minute.minute == 12
    assert "Kane" in pen.raw_text
    # Deep link into the match section of the stage article.
    assert pen.url == (
        "https://en.wikipedia.org/wiki/2026_FIFA_World_Cup_Group_L#England_vs_Croatia"
    )


def test_goal_minutes_cross_check_bbc_golden():
    """Wikipedia's goal/penalty minutes agree with the independent BBC golden."""
    w = wikipedia.parse(_raw("fd537409"), match_id="fd537409", retrieved_at=RETRIEVED_AT)
    scored = {IncidentType.GOAL, IncidentType.PENALTY_SCORED}
    w_mins = {(c.minute.minute, c.minute.added) for c in w if c.incident_type in scored}
    bbc = read_claims_jsonl(FIXTURES / "fd537409" / "golden" / "bbc.jsonl")
    bbc_mins = {(c.minute.minute, c.minute.added) for c in bbc}
    assert w_mins == bbc_mins == {(12, 0), (36, 0), (42, 0), (45, 5), (47, 0), (85, 0)}


def test_quiet_match_is_empty():
    claims = wikipedia.parse(_raw("fd537369"), match_id="fd537369", retrieved_at=RETRIEVED_AT)
    assert claims == []
    assert _golden("fd537369") == ""


def test_selects_match_by_tla_not_leaking_other_boxes():
    """Passing the wrong TLAs (or an unknown pair) selects no box -> no claims.

    Proves the parser keys on the match's own team codes, not on whatever football box
    happens to appear first in the multi-match stage article.
    """
    raw = _raw("fd537409")
    # Explicit correct pair reproduces the 6 goals.
    right = wikipedia.parse(
        raw, match_id="fd537409", retrieved_at=RETRIEVED_AT, home_tla="ENG", away_tla="CRO"
    )
    assert len(right) == 6
    # An unknown pair matches no box in the article.
    none = wikipedia.parse(
        raw, match_id="fd537409", retrieved_at=RETRIEVED_AT, home_tla="ZZZ", away_tla="YYY"
    )
    assert none == []


def test_goals_from_line_classifies_penalty_and_own_goal():
    """Unit check of the scorer-line classifier: pen. -> penalty_scored, else goal."""
    line = "*[[Harry Kane|Kane]] 12&apos; pen., 42&apos;"
    import html as _html

    goals = wikipedia._goals_from_line(_html.unescape(line))
    assert goals == [("12", IncidentType.PENALTY_SCORED), ("42", IncidentType.GOAL)]
    og = wikipedia._goals_from_line("[[Someone|X]] 55' (o.g.)")
    assert og == [("55", IncidentType.GOAL)]
    stoppage = wikipedia._goals_from_line("[[Petar Musa|Musa]] 45+5'")
    assert stoppage == [("45+5", IncidentType.GOAL)]
