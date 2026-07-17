"""Extraction prompt builder (SPEC §6).

Turns a cluster's claims + spine context into the single headless prompt shared by
every provider (``claude -p``, ``codex exec``, ollama). The prompt is a pure
function of its inputs (deterministic ordering) so two providers see byte-identical
instructions and their outputs are comparable by the consensus comparator.

The provider is asked for ONE ``IncidentDraft`` JSON object matching
``incident_draft.schema.json`` — nothing else — so the raw stdout can be parsed and
schema-validated (SPEC §3.7).
"""

from __future__ import annotations

import json
from typing import Sequence

from wdp.claim import Claim

_INSTRUCTIONS = """\
You are an extraction function for a football-officiating audit. From the source
reports below (all describing ONE incident in a single match), produce exactly ONE
JSON object describing the incident. Output ONLY the JSON object — no prose, no
markdown fences.

The object MUST match this shape (all keys required):
{
  "match_id": string,
  "type": one of the allowed incident types,
  "minute": {"period": 1-5, "minute": int, "added": int},
  "on_field_decision": string (referee's call before VAR; "" if n/a),
  "final_decision": string (call that stood; "" if n/a),
  "overturned": boolean (true iff VAR changed the on-field call),
  "participants": [{"role": string, "player_name": string, "team_name": string}],
  "confidence_notes": string (your caveats)
}

Rules:
- Use ONLY the match_id given below.
- type MUST be one of: %(types)s
- Prefer the minute the majority of sources agree on.
- Names go in player_name / team_name as written; do not invent IDs.
- If sources conflict, pick the best-supported value and note it in confidence_notes.
"""


def _claim_line(c: Claim) -> str:
    m = c.minute
    minute = f"{m.period}:{m.minute}" + (f"+{m.added}" if m.added else "")
    ent = ""
    if c.entities:
        ent = " entities=" + json.dumps(c.entities, sort_keys=True, ensure_ascii=False)
    return (
        f"- [{c.source_id} @ {minute}] type={c.incident_type.value}{ent}\n"
        f"    {c.raw_text.strip()}"
    )


def _spine_summary(spine: dict | None) -> str:
    if not spine:
        return "(no spine context available)"
    home = (spine.get("home_team") or {}).get("name", "?")
    away = (spine.get("away_team") or {}).get("name", "?")
    dur = (spine.get("score") or {}).get("duration", "REGULAR")
    ref = spine.get("referee") or (spine.get("referees") or [{}])
    ref_name = ref.get("name") if isinstance(ref, dict) else (ref[0] or {}).get("name")
    parts = [f"teams: {home} vs {away}", f"duration: {dur}"]
    if ref_name:
        parts.append(f"referee: {ref_name}")
    return "; ".join(parts)


def build_prompt(
    match_id: str,
    claims: Sequence[Claim],
    spine: dict | None = None,
    *,
    allowed_types: Sequence[str],
) -> str:
    """Build the deterministic extraction prompt for one cluster (SPEC §6)."""
    ordered = sorted(claims, key=lambda c: (c.source_id, c.claim_id))
    header = _INSTRUCTIONS % {"types": ", ".join(allowed_types)}
    body = "\n".join(
        [
            f"match_id: {match_id}",
            f"spine: {_spine_summary(spine)}",
            "",
            "Source reports:",
            *[_claim_line(c) for c in ordered],
        ]
    )
    return f"{header}\n{body}\n"
