"""Shadow certainty-tier scorer + coverage density (SPEC §1 ``score/``, §3.4, §8).

SHADOW MODE: the tier is informational in v1 (SPEC §3.4). Public surface:

- :class:`Evidence` — SPEC §3.4 ``evidence:`` block + shadow diagnostics.
- :func:`score_cluster` / :func:`score_match` — assign tiers, compute density.
- :class:`ScoringConfig` / :func:`load_scoring_config` — rules/scoring.yaml.
- :class:`CoverageDensity` / :class:`MatchScore` — per-match outputs.
- :func:`write_match_score` — deterministic ``data/score/{match_id}.json`` writer.
"""

from __future__ import annotations

from wdp.score.core import (
    CoverageDensity,
    Evidence,
    MatchScore,
    ScoredCluster,
    ScoringConfig,
    TierRule,
    assign_tier,
    field_agreement,
    load_scoring_config,
    score_cluster,
    score_match,
    spine_consistent,
)
from wdp.score.store import match_score_to_json, score_path, write_match_score

__all__ = [
    "CoverageDensity",
    "Evidence",
    "MatchScore",
    "ScoredCluster",
    "ScoringConfig",
    "TierRule",
    "assign_tier",
    "field_agreement",
    "load_scoring_config",
    "match_score_to_json",
    "score_cluster",
    "score_match",
    "score_path",
    "spine_consistent",
    "write_match_score",
]
