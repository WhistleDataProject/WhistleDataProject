"""Extraction-output writer (SPEC §6, §8). LOCAL artifact.

Extraction is a LOCAL step (SPEC §8: "No extraction, no canon, no build" in the
Actions daily ritual), and provider output is non-deterministic, so drafts are NOT
committed under ``data/``. They land in ``build/extract/{match_id}.json`` (``build/``
is gitignored, SPEC §1) as the input the review UI reads: per cluster, each
provider's draft plus the consensus report.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from wdp.extract.consensus import ConsensusReport
from wdp.extract.draft import IncidentDraft


class ClusterExtraction(BaseModel):
    """All providers' drafts for one cluster + their consensus report."""

    cluster_key: str
    drafts: dict[str, IncidentDraft]  # provider name -> draft
    failures: dict[str, str] = {}  # provider name -> error (Tier B signal)
    consensus: ConsensusReport | None = None


class MatchExtraction(BaseModel):
    """Everything ``wdp extract`` produces for one match (build/extract)."""

    match_id: str
    extractors: list[str]
    clusters: list[ClusterExtraction]


def extraction_to_json(extraction: MatchExtraction) -> str:
    """Serialize a :class:`MatchExtraction` to deterministic pretty JSON."""
    return (
        json.dumps(
            extraction.model_dump(mode="json"),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n"
    )


def extraction_path(match_id: str, root: str | Path = Path("build/extract")) -> Path:
    """``build/extract/{match_id}.json`` (SPEC §1: build/ is gitignored/local)."""
    return Path(root) / f"{match_id}.json"


def write_extraction(
    extraction: MatchExtraction, root: str | Path = Path("build/extract")
) -> Path:
    """Write a match's extraction output deterministically."""
    path = extraction_path(extraction.match_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(extraction_to_json(extraction), encoding="utf-8")
    return path
