"""IncidentDraft model + strict JSON-Schema validation (SPEC §3.7, §6).

An :class:`IncidentDraft` is one provider's extraction of a single candidate
incident from a cluster's claims. Fields follow SPEC §3.7 exactly: participants
carry *name strings only* (``player_name`` / ``team_name``), resolved to IDs later
in the review UI. Free-text fields (``on_field_decision`` / ``final_decision`` /
``confidence_notes``) are informational and ignored by consensus (SPEC §6).

The canonical contract is the JSON Schema in ``incident_draft.schema.json`` (the
"strict JSON Schema in repo" of SPEC §3.7). :func:`validate_draft` checks a raw
dict against it; :class:`IncidentDraft` is a convenience pydantic mirror for
in-process use. A provider's output is only accepted once it passes the SCHEMA —
schema violations are extraction failures (retried once, then Tier B, SPEC §3.7).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator
from pydantic import BaseModel

#: The strict JSON Schema (SPEC §3.7 "strict JSON Schema in repo").
SCHEMA_PATH = Path(__file__).resolve().parent / "incident_draft.schema.json"


class DraftMinute(BaseModel):
    """SPEC §3.1 minute inside a draft."""

    period: int
    minute: int
    added: int = 0


class DraftParticipant(BaseModel):
    """A participant with name strings only (SPEC §3.7; IDs resolved later)."""

    role: str
    player_name: str = ""
    team_name: str = ""


class IncidentDraft(BaseModel):
    """Extraction output (SPEC §3.7). Mirror of ``incident_draft.schema.json``."""

    match_id: str
    type: str
    minute: DraftMinute
    on_field_decision: str = ""
    final_decision: str = ""
    overturned: bool = False
    participants: list[DraftParticipant] = []
    confidence_notes: str = ""

    def to_schema_dict(self) -> dict:
        """Plain dict in the schema's field shape (for validation / persistence)."""
        return self.model_dump(mode="json")


@lru_cache(maxsize=1)
def _schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(_schema())


class SchemaValidationError(ValueError):
    """A draft failed strict schema validation (SPEC §3.7 extraction failure)."""


def schema_errors(data: dict) -> list[str]:
    """Return human-readable schema violations for ``data`` (empty ⇒ valid)."""
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(e.path))
    return [
        f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors
    ]


def is_schema_valid(data: dict) -> bool:
    """True iff ``data`` satisfies the strict IncidentDraft schema."""
    return _validator().is_valid(data)


def validate_draft(data: dict) -> IncidentDraft:
    """Validate a raw draft dict against the strict schema, then model it.

    Raises :class:`SchemaValidationError` (with the collected violations) on any
    schema failure — the SPEC §3.7 "schema violation = extraction failure" gate.
    """
    errors = schema_errors(data)
    if errors:
        raise SchemaValidationError(
            "IncidentDraft schema validation failed: " + "; ".join(errors)
        )
    return IncidentDraft.model_validate(data)
