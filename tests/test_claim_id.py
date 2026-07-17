"""claim_id is deterministic + field-sensitive (SPEC §2).

The audit re-parses claims from archived raw on every rebuild, so a claim's
identity must be a pure function of its content — stable across re-parses, and
sensitive to every field in the SPEC §2 recipe.
"""

import hashlib
import re

from wdp.claim import (
    CLAIM_ID_HEX_LEN,
    CLAIM_ID_PREFIX,
    IncidentType,
    make_claim_id,
)

BASE = dict(
    source_id="bbc",
    match_id="fd537409",
    minute_raw="12'",
    incident_type="penalty_scored",
    raw_text="H. Kane Penalty 12'",
)


def _id(**overrides) -> str:
    args = {**BASE, **overrides}
    return make_claim_id(**args)


def test_prefix_and_length():
    cid = _id()
    assert cid.startswith(CLAIM_ID_PREFIX)
    body = cid[len(CLAIM_ID_PREFIX) :]
    assert len(body) == CLAIM_ID_HEX_LEN == 16
    assert re.fullmatch(r"[0-9a-f]{16}", body)  # lowercase hex only


def test_matches_exact_spec_recipe():
    # clm_ + first 16 hex of sha256(source_id|match_id|minute_raw|incident_type|raw_text)
    payload = "bbc|fd537409|12'|penalty_scored|H. Kane Penalty 12'"
    expect = CLAIM_ID_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    assert _id() == expect


def test_stable_across_reparses():
    # Same inputs (and an enum vs its string value) -> identical id, every time.
    assert _id() == _id()
    assert _id(incident_type="penalty_scored") == _id(
        incident_type=IncidentType.PENALTY_SCORED
    )


def test_sensitive_to_each_field():
    base = _id()
    assert _id(source_id="guardian") != base
    assert _id(match_id="fd537385") != base
    assert _id(minute_raw="45'+2") != base
    assert _id(incident_type="goal") != base
    assert _id(raw_text="H. Kane Goal 42'") != base


def test_all_five_fields_distinct_ids():
    # No two single-field mutations collide (recipe uses all five fields).
    variants = {
        _id(),
        _id(source_id="guardian"),
        _id(match_id="fd537385"),
        _id(minute_raw="45'+2"),
        _id(incident_type="goal"),
        _id(raw_text="different"),
    }
    assert len(variants) == 6
