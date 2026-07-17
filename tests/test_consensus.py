"""Consensus comparator (SPEC §6) — informational field-level diffs.

Acceptance (M4 box 1): consensus comparison reports field-level diffs. Tolerance:
exact on match_id/type/overturned/participants, minute within ±1, free text
ignored. Gates nothing in v1 — a mismatch is only a Tier B routing signal.
"""

from __future__ import annotations

from wdp.extract import compare
from wdp.extract.draft import IncidentDraft


def draft(**over) -> IncidentDraft:
    base = {
        "match_id": "fd537409",
        "type": "var_overturn_penalty_awarded",
        "minute": {"period": 2, "minute": 63, "added": 0},
        "on_field_decision": "no penalty",
        "final_decision": "penalty",
        "overturned": True,
        "participants": [
            {"role": "won_by", "player_name": "A. Player", "team_name": "Team X"}
        ],
        "confidence_notes": "",
    }
    base.update(over)
    return IncidentDraft.model_validate(base)


def field(report, name):
    return next(d for d in report.diffs if d.field == name)


def test_identical_drafts_agree():
    report = compare({"claude-code": draft(), "codex-cli": draft()})
    assert report.agree
    assert not report.tier_b_signal
    assert report.disagreements() == []
    assert report.providers == ["claude-code", "codex-cli"]


def test_single_provider_trivially_agrees():
    report = compare({"claude-code": draft()})
    assert report.agree
    assert not report.tier_b_signal


def test_minute_within_one_agrees():
    report = compare(
        {
            "claude-code": draft(minute={"period": 2, "minute": 63, "added": 0}),
            "codex-cli": draft(minute={"period": 2, "minute": 64, "added": 0}),
        }
    )
    assert field(report, "minute").agree
    assert report.agree


def test_minute_off_by_two_disagrees():
    report = compare(
        {
            "claude-code": draft(minute={"period": 2, "minute": 63, "added": 0}),
            "codex-cli": draft(minute={"period": 2, "minute": 65, "added": 0}),
        }
    )
    assert not field(report, "minute").agree
    assert report.tier_b_signal
    assert "minute" in [d.field for d in report.disagreements()]


def test_different_period_disagrees_on_minute():
    report = compare(
        {
            "claude-code": draft(minute={"period": 1, "minute": 45, "added": 0}),
            "codex-cli": draft(minute={"period": 2, "minute": 45, "added": 0}),
        }
    )
    assert not field(report, "minute").agree


def test_type_and_overturned_are_exact():
    report = compare(
        {
            "claude-code": draft(type="var_no_change", overturned=False),
            "codex-cli": draft(type="var_overturn_penalty_awarded", overturned=True),
        }
    )
    fields = {d.field for d in report.disagreements()}
    assert {"type", "overturned"} <= fields


def test_participants_compared_exactly():
    report = compare(
        {
            "claude-code": draft(),
            "codex-cli": draft(
                participants=[
                    {"role": "won_by", "player_name": "Different", "team_name": "Team X"}
                ]
            ),
        }
    )
    assert not field(report, "participants").agree


def test_participant_order_does_not_matter():
    two = [
        {"role": "won_by", "player_name": "P1", "team_name": "T1"},
        {"role": "conceded_by", "player_name": "P2", "team_name": "T2"},
    ]
    report = compare(
        {
            "claude-code": draft(participants=two),
            "codex-cli": draft(participants=list(reversed(two))),
        }
    )
    assert field(report, "participants").agree


def test_free_text_fields_ignored():
    report = compare(
        {
            "claude-code": draft(
                on_field_decision="X", final_decision="Y", confidence_notes="lots"
            ),
            "codex-cli": draft(
                on_field_decision="totally different",
                final_decision="also different",
                confidence_notes="none",
            ),
        }
    )
    assert report.agree
    assert not report.tier_b_signal


def test_report_records_per_provider_values():
    report = compare(
        {
            "claude-code": draft(type="var_no_change"),
            "codex-cli": draft(type="var_overturn_penalty_awarded"),
        }
    )
    type_diff = field(report, "type")
    assert type_diff.values == {
        "claude-code": "var_no_change",
        "codex-cli": "var_overturn_penalty_awarded",
    }
