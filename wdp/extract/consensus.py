"""Consensus comparator for extraction drafts (SPEC §6). INFORMATIONAL ONLY.

Compares the drafts produced by the configured providers for one cluster and
reports field-level diffs. It GATES NOTHING in v1 (SPEC §6: "informational only");
a mismatch is a Tier B *routing signal* the review UI can surface, nothing more.

Consensus tolerance (SPEC §6):
- exact match required on ``match_id``, ``type``, ``overturned``, and participant
  ``role`` + resolved entities (compared here as role + name strings, since
  alias resolution happens later);
- ``minute`` agrees within ±1 (same period);
- free-text fields (``on_field_decision`` / ``final_decision`` /
  ``confidence_notes``) are ignored.
"""

from __future__ import annotations

from pydantic import BaseModel

from wdp.extract.draft import IncidentDraft

#: Fields ignored by consensus (SPEC §6 "free-text fields ignored").
IGNORED_FIELDS = ("on_field_decision", "final_decision", "confidence_notes")


class FieldDiff(BaseModel):
    """One compared field: each provider's value + whether they all agree."""

    field: str
    values: dict[str, object]  # provider name -> its value for this field
    agree: bool


class ConsensusReport(BaseModel):
    """Field-level comparison of >=1 providers' drafts for one cluster (SPEC §6)."""

    providers: list[str]
    agree: bool  # all compared fields agree
    tier_b_signal: bool  # any mismatch ⇒ Tier B routing signal (informational)
    diffs: list[FieldDiff]

    def disagreements(self) -> list[FieldDiff]:
        """Only the fields where providers disagree (the reportable diffs)."""
        return [d for d in self.diffs if not d.agree]


def _participant_sig(draft: IncidentDraft) -> list[list[str]]:
    """Deterministic participant signature: sorted role/player/team triples."""
    triples = [
        [p.role, p.player_name, p.team_name] for p in draft.participants
    ]
    return sorted(triples)


def _minutes_agree(drafts: list[IncidentDraft]) -> bool:
    """True iff all drafts share a period and effective minutes span <=1 (±1)."""
    periods = {d.minute.period for d in drafts}
    if len(periods) != 1:
        return False
    effective = [d.minute.minute + d.minute.added for d in drafts]
    return max(effective) - min(effective) <= 1


def compare(drafts: dict[str, IncidentDraft]) -> ConsensusReport:
    """Compare providers' drafts and report field-level diffs (SPEC §6).

    ``drafts`` maps provider name -> its :class:`IncidentDraft`. With a single
    provider everything trivially agrees. Ordering of providers in the report is
    stable (sorted by name).
    """
    names = sorted(drafts)
    ordered = [drafts[n] for n in names]

    def field_values(getter):
        return {n: getter(drafts[n]) for n in names}

    def all_equal(getter) -> bool:
        vals = [getter(d) for d in ordered]
        return all(v == vals[0] for v in vals)

    diffs: list[FieldDiff] = [
        FieldDiff(
            field="match_id",
            values=field_values(lambda d: d.match_id),
            agree=all_equal(lambda d: d.match_id),
        ),
        FieldDiff(
            field="type",
            values=field_values(lambda d: d.type),
            agree=all_equal(lambda d: d.type),
        ),
        FieldDiff(
            field="overturned",
            values=field_values(lambda d: d.overturned),
            agree=all_equal(lambda d: d.overturned),
        ),
        FieldDiff(
            field="minute",
            values=field_values(
                lambda d: {
                    "period": d.minute.period,
                    "minute": d.minute.minute,
                    "added": d.minute.added,
                }
            ),
            agree=_minutes_agree(ordered),
        ),
        FieldDiff(
            field="participants",
            values=field_values(_participant_sig),
            agree=all_equal(_participant_sig),
        ),
    ]
    agree = all(d.agree for d in diffs)
    return ConsensusReport(
        providers=names,
        agree=agree,
        tier_b_signal=not agree,
        diffs=diffs,
    )
