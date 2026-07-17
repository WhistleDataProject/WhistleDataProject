"""BBC parser reproduces the fixture golden byte-identically (SPEC §4/§10).

THE FIXTURES DEFINE CORRECTNESS (SPEC §4): the golden bbc.jsonl is the source of
truth the parser must reproduce exactly. (Per-source golden filename ``bbc.jsonl``
alongside ``guardian.jsonl`` / ``espn.jsonl`` — one golden per source, no collision.) The golden for fd537409 (England 4-2
Croatia) is the six minute-stamped scoring incidents BBC's own ``sportDataEvent``
feed records — each cross-checked against the raw HTML and against the independent
ESPN keyEvents / TheSportsDB timelines in the same fixture (12' Kane penalty, 36'
Baturina, 42' Kane, 45'+5 Musa, 47' Bellingham, 85' Rashford).

The BBC live-text commentary *stream* is client-paged (newestFirst, pageSize 20),
so a saved snapshot embeds only page 1 — for this finished match, post-match
wrap-up with no in-play minutes. The parser therefore does not (and the golden must
not) claim VAR/card/substitution entries that are not present in the archived feed.
"""

from pathlib import Path

import pytest

from wdp.claim import Claim, claims_to_jsonl, read_claims_jsonl
from wdp.parsers import bbc

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MATCH_ID = "fd537409"
# Deterministic capture time (fixtures/fd537409/raw/CAPTURE_STATUS.md: 2026-07-17
# ~19:20 UTC). retrieved_at is recorded on claims but excluded from claim_id.
RETRIEVED_AT = "2026-07-17T19:20:00Z"


@pytest.fixture
def raw_html() -> str:
    return (FIXTURES / MATCH_ID / "raw" / "bbc.html").read_text(encoding="utf-8")


@pytest.fixture
def golden_text() -> str:
    return (FIXTURES / MATCH_ID / "golden" / "bbc.jsonl").read_text(encoding="utf-8")


def test_reproduces_golden_byte_identically(raw_html, golden_text):
    claims = bbc.parse(raw_html, match_id=MATCH_ID, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(claims) == golden_text


def test_parse_is_deterministic(raw_html):
    first = bbc.parse(raw_html, match_id=MATCH_ID, retrieved_at=RETRIEVED_AT)
    second = bbc.parse(raw_html, match_id=MATCH_ID, retrieved_at=RETRIEVED_AT)
    assert claims_to_jsonl(first) == claims_to_jsonl(second)


def test_claims_are_valid_and_expected(raw_html):
    claims = bbc.parse(raw_html, match_id=MATCH_ID, retrieved_at=RETRIEVED_AT)
    assert len(claims) == 6
    assert all(isinstance(c, Claim) for c in claims)
    # Chronological order (period, minute, added): first-half stoppage precedes 2nd half.
    order = [(c.minute.period, c.minute.minute, c.minute.added) for c in claims]
    assert order == sorted(order)
    # The 12' incident is the (VAR-retaken) scored penalty by Kane.
    pen = claims[0]
    assert pen.incident_type == "penalty_scored"
    assert pen.minute.minute == 12 and pen.minute.period == 1
    assert "Kane" in pen.raw_text
    assert pen.source_id == "bbc"
    assert pen.archived_url is None and pen.archive_status == "pending"
    assert pen.entities is None


def test_golden_round_trips_through_model(golden_text):
    # Golden lines are valid Claim JSON and re-serialize identically (immutability
    # of on-disk shape).
    claims = read_claims_jsonl(FIXTURES / MATCH_ID / "golden" / "bbc.jsonl")
    assert claims_to_jsonl(claims) == golden_text


def test_url_derived_from_asset_id(raw_html):
    claims = bbc.parse(raw_html, match_id=MATCH_ID, retrieved_at=RETRIEVED_AT)
    assert claims[0].url == "https://www.bbc.com/sport/football/live/cp36z3qpzrxt"
