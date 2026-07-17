"""Deterministic shadow-score writer (SPEC §1 ``score/``, §3.4, §8).

Persists a match's shadow-score output — the per-cluster evidence vectors
(SPEC §3.4) and the coverage-density metric (SPEC §8) — to
``data/score/{match_id}.json``. SPEC §1 names ``score/`` "certainty tiers (shadow
mode)"; the output lives under ``data/`` so the SPEC §9 Actions boundary (commit
only under ``data/``) can stage it.

Byte-deterministic (``sort_keys=True``, clusters already emitted in ``cluster_key``
order by :func:`wdp.score.core.score_match`), so re-running the daily ritual over
unchanged claims rewrites an identical file (SPEC §10 determinism).
"""

from __future__ import annotations

import json
from pathlib import Path

from wdp.score.core import MatchScore


def match_score_to_json(match_score: MatchScore) -> str:
    """Serialize a :class:`MatchScore` to deterministic pretty JSON."""
    return (
        json.dumps(
            match_score.model_dump(mode="json"),
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
        )
        + "\n"
    )


def score_path(match_id: str, root: str | Path = Path("data/score")) -> Path:
    """``data/score/{match_id}.json`` (SPEC §1 layout)."""
    return Path(root) / f"{match_id}.json"


def write_match_score(
    match_score: MatchScore, root: str | Path = Path("data/score")
) -> Path:
    """Write a match's shadow score to ``data/score/{match_id}.json`` deterministically."""
    path = score_path(match_score.match_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(match_score_to_json(match_score), encoding="utf-8")
    return path
