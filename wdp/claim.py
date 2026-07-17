"""Claim model + deterministic ``claim_id`` + JSONL writer (SPEC §2, §3.1-3.3).

A :class:`Claim` is the atomic unit of the audit: one minute-stamped incident
*as a single source reported it*, before any cross-source clustering. Parsers
(``wdp/parsers/*``) turn archived raw into ``[Claim]``; the clusterer later groups
claims into candidate incidents. This module is the source-agnostic backbone every
parser shares — bbc is the first, guardian/espn/wikipedia/etc. follow the same
pattern.

Why the id is deterministic (SPEC §2): claims are re-parsed from archived raw on
every rebuild, so a claim's identity must be a pure function of its content, never
of parse time or list position. :func:`make_claim_id` hashes exactly the five
content fields SPEC §2 names; the same incident text re-parsed yields the same
``claim_id``, and changing any one field changes it.

Immutability (SPEC §3.2): a claim is frozen after parse *except* ``archived_url``
and ``archive_status``, which the snapshot queue updates in place. ``entities`` is
null at parse time and filled post alias-resolution (``wdp/entities.py``).
"""

from __future__ import annotations

import hashlib
import json
import re
from enum import Enum
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, Field

CLAIM_ID_PREFIX = "clm_"
#: SPEC §2: first 16 hex chars of the sha256 digest form the id body.
CLAIM_ID_HEX_LEN = 16


# --- controlled vocabularies (SPEC §3.3) --------------------------------------


class IncidentType(str, Enum):
    """Controlled ``incident_type`` vocabulary (SPEC §3.3), shared by claims and
    incidents. A ``str`` enum so it serializes to its bare string value in JSON."""

    GOAL = "goal"
    CARD_YELLOW = "card_yellow"
    CARD_RED = "card_red"
    CARD_SECOND_YELLOW = "card_second_yellow"
    SUBSTITUTION = "substitution"
    PENALTY_AWARDED = "penalty_awarded"
    PENALTY_SCORED = "penalty_scored"
    PENALTY_MISSED = "penalty_missed"
    PENALTY_SAVED = "penalty_saved"
    VAR_CHECK_PENALTY = "var_check_penalty"
    VAR_CHECK_GOAL = "var_check_goal"
    VAR_CHECK_RED = "var_check_red"
    VAR_CHECK_MISTAKEN_IDENTITY = "var_check_mistaken_identity"
    VAR_OVERTURN_PENALTY_AWARDED = "var_overturn_penalty_awarded"
    VAR_OVERTURN_PENALTY_RESCINDED = "var_overturn_penalty_rescinded"
    VAR_OVERTURN_GOAL_ALLOWED = "var_overturn_goal_allowed"
    VAR_OVERTURN_GOAL_DISALLOWED = "var_overturn_goal_disallowed"
    VAR_OVERTURN_RED_ISSUED = "var_overturn_red_issued"
    VAR_OVERTURN_CARD_RESCINDED = "var_overturn_card_rescinded"
    VAR_NO_CHANGE = "var_no_change"
    OFFSIDE_FLAG = "offside_flag"
    OTHER = "other"


ArchiveStatus = str  # pending | snapshotted | failed (SPEC §3.2)


# --- Minute (SPEC §3.1) -------------------------------------------------------

#: base minute -> period. 1,2 = halves; 3,4 = extra time; 5 = shootout (SPEC §3.1).
#: BBC/most sources keep a *running* match minute, so period is derived from it:
#: <=45 first half, <=90 second, <=105 ET1, <=120 ET2. A first-half stoppage entry
#: like "45'+5" has base minute 45 -> period 1 (added time stays in ``added``).
def _period_for(base_minute: int) -> int:
    if base_minute <= 45:
        return 1
    if base_minute <= 90:
        return 2
    if base_minute <= 105:
        return 3
    if base_minute <= 120:
        return 4
    return 5


#: Captures base minute and optional stoppage ``+N`` in the myriad source spellings:
#: "12'", "45'+5", "45+2", "63 min", "90'+7'".
_BASE_RE = re.compile(r"(\d+)")
_ADDED_RE = re.compile(r"\+\s*(\d+)")


class Minute(BaseModel):
    """SPEC §3.1 minute: ``{period: 1|2|3|4|5, minute: int, added: int}``.

    ``minute`` is the running match minute; ``added`` is stoppage time. "45+2"
    parses to ``{period: 1, minute: 45, added: 2}``.
    """

    period: int
    minute: int
    added: int = 0

    @classmethod
    def parse(cls, raw: str, period: int | None = None) -> "Minute":
        """Parse a source minute string ("12'", "45'+5", "45+2") into a Minute.

        ``period`` overrides the derived period (e.g. for a shootout entry a source
        would otherwise render with an ambiguous minute). Raises on a string with no
        digits — a minute-less entry is not a valid incident claim.
        """
        base_m = _BASE_RE.search(raw)
        if not base_m:
            raise ValueError(f"no minute digits in {raw!r}")
        base = int(base_m.group(1))
        added_m = _ADDED_RE.search(raw)
        added = int(added_m.group(1)) if added_m else 0
        return cls(
            period=period if period is not None else _period_for(base),
            minute=base,
            added=added,
        )


# --- Claim (SPEC §3.2) --------------------------------------------------------


class Claim(BaseModel):
    """One source's minute-stamped report of one incident (SPEC §3.2).

    Field order matches SPEC §3.2 exactly so serialized JSONL is spec-shaped.
    Immutable after parse except ``archived_url`` / ``archive_status`` (snapshot
    queue, SPEC §3.2). ``entities`` is null until alias resolution.
    """

    claim_id: str
    source_id: str
    url: str
    archived_url: str | None = None
    archive_status: ArchiveStatus = "pending"
    retrieved_at: str
    match_id: str
    minute: Minute
    incident_type: IncidentType
    description: str
    raw_text: str
    entities: dict | None = None


# --- deterministic claim_id (SPEC §2) -----------------------------------------


def make_claim_id(
    source_id: str,
    match_id: str,
    minute_raw: str,
    incident_type: str | IncidentType,
    raw_text: str,
) -> str:
    """Deterministic ``claim_id`` (SPEC §2).

    ``clm_`` + first 16 hex of ``sha256(source_id | match_id | minute_raw |
    incident_type | raw_text)``, where ``|`` is a literal pipe joining the five
    content fields (UTF-8). Stable across re-parses (pure function of content) and
    sensitive to every field. ``minute_raw`` is the *original* minute string as it
    appeared in the source ("45+2", "12'"), not the parsed :class:`Minute`.
    """
    itype = incident_type.value if isinstance(incident_type, IncidentType) else incident_type
    payload = "|".join([source_id, match_id, minute_raw, itype, raw_text])
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return CLAIM_ID_PREFIX + digest[:CLAIM_ID_HEX_LEN]


# --- deterministic ordering + JSONL writer (SPEC §1 layout, §3.2) -------------


def claim_sort_key(claim: Claim) -> tuple:
    """Chronological, source-stable ordering key for deterministic JSONL output.

    Sort by (period, minute, added) — chronological, so a first-half stoppage entry
    ("45'+5") precedes a second-half one ("47'") — then by ``claim_id`` as a total,
    content-derived tiebreak (independent of parse/list order).
    """
    m = claim.minute
    return (m.period, m.minute, m.added, claim.claim_id)


def sort_claims(claims: Iterable[Claim]) -> list[Claim]:
    return sorted(claims, key=claim_sort_key)


def claims_to_jsonl(claims: Iterable[Claim]) -> str:
    """Serialize claims to deterministic JSONL text (one claim per line, sorted).

    ``model_dump(mode="json")`` renders nested Minute + the ``IncidentType`` enum as
    JSON-native values; field order follows SPEC §3.2. ``ensure_ascii=False`` keeps
    accented source names (Sučić, Mbappé) literal.
    """
    lines = [
        json.dumps(c.model_dump(mode="json"), ensure_ascii=False)
        for c in sort_claims(claims)
    ]
    return "\n".join(lines) + "\n" if lines else ""


def claims_path(match_id: str, source_id: str, root: str | Path = Path("data/claims")) -> Path:
    """``data/claims/{match_id}/{source_id}.jsonl`` (SPEC §1 layout)."""
    return Path(root) / match_id / f"{source_id}.jsonl"


def write_claims_jsonl(
    claims: Iterable[Claim],
    match_id: str,
    source_id: str,
    root: str | Path = Path("data/claims"),
) -> Path:
    """Write claims to ``data/claims/{match_id}/{source_id}.jsonl`` deterministically."""
    path = claims_path(match_id, source_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(claims_to_jsonl(claims), encoding="utf-8")
    return path


def read_claims_jsonl(path: str | Path) -> list[Claim]:
    """Read a claims JSONL file back into ``[Claim]`` (round-trips the writer)."""
    text = Path(path).read_text(encoding="utf-8")
    return [Claim.model_validate_json(line) for line in text.splitlines() if line.strip()]
