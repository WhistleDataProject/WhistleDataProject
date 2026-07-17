"""Decisions file — the human review record (SPEC §3.5, §7).

The review UI writes one entry per candidate cluster to
``data/decisions/{match_id}.yaml``; ``wdp canon`` (M4 T4.7) reads it. This module
owns that contract: the :class:`Decision` model, deterministic (cluster_key-ordered)
serialization, upsert-by-``cluster_key`` (re-deciding replaces the prior entry),
and ``incident_seq`` assignment for approvals.

SPEC §3.5 shape::

    - cluster_key: "..."          # deterministic cluster fingerprint
      action: approve             # approve|reject|dispute
      incident_seq: 2
      overrides:                  # human fixes to the extracted draft
        participants: [...]
        minute: {...}
      citation_roles: {clm_x: primary, clm_y: secondary}
      note: ""

The file round-trips byte-for-byte through read -> write (SPEC §10 / acceptance).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

Action = Literal["approve", "reject", "dispute"]
VALID_ACTIONS = ("approve", "reject", "dispute")


class DecisionMinute(BaseModel):
    """Human minute override (SPEC §3.1 shape)."""

    period: int
    minute: int
    added: int = 0


class DecisionParticipant(BaseModel):
    """A human-corrected participant (SPEC §3.5 overrides.participants)."""

    role: str
    player_name: str = ""
    team_name: str = ""


class DecisionOverrides(BaseModel):
    """Human fixes to the extracted draft (all optional; omitted when unset)."""

    type: str | None = None
    minute: DecisionMinute | None = None
    participants: list[DecisionParticipant] | None = None

    def is_empty(self) -> bool:
        return self.type is None and self.minute is None and self.participants is None


class Decision(BaseModel):
    """One reviewer decision on one candidate cluster (SPEC §3.5)."""

    cluster_key: str
    action: Action
    incident_seq: int | None = None
    overrides: DecisionOverrides = DecisionOverrides()
    citation_roles: dict[str, str] = {}
    note: str = ""

    def to_yaml_dict(self) -> dict:
        """Plain dict for YAML — omits empty overrides / seq for a clean file."""
        out: dict = {"cluster_key": self.cluster_key, "action": self.action}
        if self.incident_seq is not None:
            out["incident_seq"] = self.incident_seq
        if not self.overrides.is_empty():
            out["overrides"] = self.overrides.model_dump(exclude_none=True)
        if self.citation_roles:
            out["citation_roles"] = dict(sorted(self.citation_roles.items()))
        out["note"] = self.note
        return out


def decisions_path(match_id: str, root: str | Path = Path("data/decisions")) -> Path:
    """``data/decisions/{match_id}.yaml`` (SPEC §1 layout)."""
    return Path(root) / f"{match_id}.yaml"


def read_decisions_file(path: str | Path) -> list[Decision]:
    """Read decisions from a YAML file by path (empty list when it does not exist)."""
    p = Path(path)
    if not p.is_file():
        return []
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    return [Decision.model_validate(entry) for entry in data]


def read_decisions(match_id: str, root: str | Path = Path("data/decisions")) -> list[Decision]:
    """Read a match's decisions (empty list when the file does not exist)."""
    return read_decisions_file(decisions_path(match_id, root))


def decisions_to_yaml(decisions: list[Decision]) -> str:
    """Serialize decisions to deterministic YAML (cluster_key-ordered)."""
    ordered = sorted(decisions, key=lambda d: d.cluster_key)
    payload = [d.to_yaml_dict() for d in ordered]
    return yaml.safe_dump(payload, sort_keys=True, allow_unicode=True, default_flow_style=False)


def write_decisions(
    decisions: list[Decision],
    match_id: str,
    root: str | Path = Path("data/decisions"),
) -> Path:
    """Write a match's decisions deterministically to ``data/decisions/{match}.yaml``."""
    path = decisions_path(match_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(decisions_to_yaml(decisions), encoding="utf-8")
    return path


def _next_incident_seq(existing: list[Decision]) -> int:
    """Next incident sequence for an approval (max existing approve seq + 1)."""
    seqs = [d.incident_seq for d in existing if d.action == "approve" and d.incident_seq]
    return (max(seqs) + 1) if seqs else 1


def save_decision(
    decision: Decision,
    match_id: str,
    root: str | Path = Path("data/decisions"),
) -> tuple[Decision, Path]:
    """Upsert one decision (by ``cluster_key``) into the match file (SPEC §3.5).

    Re-deciding a cluster REPLACES its prior entry. An ``approve`` without an
    ``incident_seq`` is assigned the next sequence for the match; ``reject`` /
    ``dispute`` carry no sequence. Returns the stored decision + the file path.
    """
    existing = read_decisions(match_id, root)
    others = [d for d in existing if d.cluster_key != decision.cluster_key]

    if decision.action == "approve":
        if decision.incident_seq is None:
            # Reuse a prior seq for this cluster if it had one, else assign next.
            prior = next(
                (d for d in existing if d.cluster_key == decision.cluster_key), None
            )
            decision.incident_seq = (
                prior.incident_seq
                if prior and prior.action == "approve" and prior.incident_seq
                else _next_incident_seq(others)
            )
    else:
        decision.incident_seq = None  # only approvals become canonical incidents

    updated = others + [decision]
    path = write_decisions(updated, match_id, root)
    return decision, path
