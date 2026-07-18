"""Layer 2 attribution engine — derive FAVOURS / AGAINST from canonical incidents.

SPEC §8 step 2, brief §6.2 (E3): for/against attribution is **computed**, never
hand-entered. Each canonical incident (:class:`wdp.canon.core.Incident`) is mapped
to zero or more ``(team, direction)`` rows by the versioned rules in
``rules/attribution.yaml`` (:func:`load_attribution_rules`), and every derived row
carries the ``ruleset_version`` that produced it. Editing the rules file (in a PR)
is the only way an attribution changes — the whole point of E3.

Determinism (M5 box 2, ``tests/test_attribution.py``): this module reads the rules
file and the Layer 1 incidents/matches only, and emits the derived ``attributions``
rows in a fully sorted order. It writes nothing into the Layer 1 tables, so a rule
change moves only the derived table — the property the acceptance test asserts.

Opponent resolution: a directive ``opponent_of:<role>`` names the *other* of a
match's two teams relative to the role's team. Teams on an incident may be a
canonical id (``t2``) or a raw name (``Croatia``, unresolved — players/teams are
paywall-blocked, E6), so each match team is matched against a small identity set
(canonical id, name, tla, fd_id). When the opponent cannot be resolved the row is
**skipped, never fabricated** (shadow-mode honesty).
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, field_validator

from wdp.canon.core import Incident

#: Repo-root ``rules/attribution.yaml`` (this file is wdp/build/attribution.py).
DEFAULT_ATTRIBUTION_PATH = (
    Path(__file__).resolve().parents[2] / "rules" / "attribution.yaml"
)

#: Directions a directive may assign (SPEC §8 / brief §6.2).
DIRECTIONS = ("FAVOURS", "AGAINST")
#: Subject kinds a directive may name.
SUBJECT_KINDS = ("team_of", "opponent_of")


# --- rules (rules/attribution.yaml) ------------------------------------------


class AttributionDirective(BaseModel):
    """One ``direction`` + ``subject`` rule (rules/attribution.yaml ``rules[type][]``)."""

    direction: str  # FAVOURS | AGAINST
    subject: str  # "team_of:<role>" | "opponent_of:<role>"

    @field_validator("direction")
    @classmethod
    def _valid_direction(cls, v: str) -> str:
        if v not in DIRECTIONS:
            raise ValueError(f"direction must be one of {DIRECTIONS}, got {v!r}")
        return v

    @field_validator("subject")
    @classmethod
    def _valid_subject(cls, v: str) -> str:
        kind, _, role = v.partition(":")
        if kind not in SUBJECT_KINDS or not role:
            raise ValueError(
                f"subject must be '<{'|'.join(SUBJECT_KINDS)}>:<role>', got {v!r}"
            )
        return v

    @property
    def kind(self) -> str:
        return self.subject.split(":", 1)[0]

    @property
    def role(self) -> str:
        return self.subject.split(":", 1)[1]


class AttributionRules(BaseModel):
    """Parsed ``rules/attribution.yaml`` — the attribution engine's source of truth."""

    ruleset_version: str
    rules: dict[str, list[AttributionDirective]] = {}


def load_attribution_rules(path: str | Path | None = None) -> AttributionRules:
    """Load + validate ``rules/attribution.yaml`` into an :class:`AttributionRules`."""
    path = Path(path) if path else DEFAULT_ATTRIBUTION_PATH
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return AttributionRules.model_validate(data)


# --- derived row -------------------------------------------------------------


class Attribution(BaseModel):
    """A derived FAVOURS / AGAINST row (the ``attributions`` table, Layer 2)."""

    incident_id: str
    match_id: str
    incident_type: str
    team: str
    direction: str  # FAVOURS | AGAINST
    ruleset_version: str


class MatchTeams(BaseModel):
    """The two teams of a match, each with the identity set opponent resolution uses.

    ``labels`` are the two canonical labels (a canonical id when the team resolved,
    else the name). ``identities`` maps every recognised identifier of a team (id,
    name, tla, fd_id) to that team's canonical label, so a participant's team string
    — an id *or* a raw name — resolves to a side regardless of which form it took.
    """

    match_id: str
    labels: tuple[str, str]
    identities: dict[str, str]  # any identifier -> canonical label

    def opponent_of(self, team: str) -> str | None:
        """Canonical label of the OTHER team, or ``None`` if ``team`` is unknown."""
        side = self.identities.get(team)
        if side is None:
            return None
        a, b = self.labels
        return b if side == a else a


# --- engine ------------------------------------------------------------------


def derive_attributions(
    incidents: list[Incident],
    *,
    match_teams: dict[str, MatchTeams],
    rules: AttributionRules,
) -> list[Attribution]:
    """Derive the ``attributions`` rows for ``incidents`` under ``rules`` (E3).

    For each incident, look up the directives for its ``type``; for each directive
    resolve the subject team(s) — ``team_of`` reads the team off the participant
    with that role, ``opponent_of`` reads the match's other team — and emit one row
    per ``(team, direction)``. Rows are deduplicated and returned in a deterministic
    order (incident_id, direction, team). ``ruleset_version`` is stamped on every row.
    """
    seen: set[tuple[str, str, str]] = set()
    out: list[Attribution] = []

    for inc in incidents:
        directives = rules.rules.get(inc.type, [])
        if not directives:
            continue
        teams_by_role: dict[str, set[str]] = {}
        for p in inc.participants:
            if p.team:
                teams_by_role.setdefault(p.role, set()).add(p.team)
        mt = match_teams.get(inc.match_id)

        for d in directives:
            base_teams = teams_by_role.get(d.role, set())
            for base in sorted(base_teams):
                if d.kind == "team_of":
                    team: str | None = base
                else:  # opponent_of — skip when unresolved, never fabricate
                    team = mt.opponent_of(base) if mt else None
                if not team:
                    continue
                key = (inc.incident_id, team, d.direction)
                if key in seen:
                    continue
                seen.add(key)
                out.append(
                    Attribution(
                        incident_id=inc.incident_id,
                        match_id=inc.match_id,
                        incident_type=inc.type,
                        team=team,
                        direction=d.direction,
                        ruleset_version=rules.ruleset_version,
                    )
                )

    out.sort(key=lambda a: (a.incident_id, a.direction, a.team))
    return out
