"""Deterministic candidate-cluster writer (SPEC §1 layout, §5, §8 daily).

The clusterer (:mod:`wdp.cluster.core`) is a pure function of a match's claims, so
its output is a *derived* artifact — like ``data/claims`` is derived from archived
raw. ``wdp daily`` (SPEC §8: "archive -> parse -> snapshot -> cluster -> commit")
writes it to ``data/clusters/{match_id}.json`` so the review UI and the shadow
scorer have a committed set of candidate incidents to read.

Output is byte-deterministic (``sort_keys=True``; clusters emitted in
``cluster_key`` order; ``claim_ids`` already a sorted tuple), so re-running the
daily ritual over unchanged claims produces an identical file (SPEC §10
determinism). The JSON shape mirrors the golden ``clusters.yaml`` fields.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from wdp.cluster.core import Cluster


def cluster_to_dict(c: Cluster) -> dict:
    """One cluster as a plain dict, same fields as the golden ``clusters.yaml``."""
    return {
        "cluster_key": c.cluster_key,
        "match_id": c.match_id,
        "type_group": c.type_group,
        "period": c.period,
        "minute_bucket": c.minute_bucket,
        "anchor_minute": c.anchor_minute,
        "claim_ids": list(c.claim_ids),
    }


def clusters_to_json(clusters: Iterable[Cluster]) -> str:
    """Serialize clusters to deterministic pretty JSON (``cluster_key``-ordered)."""
    ordered = sorted(clusters, key=lambda c: c.cluster_key)
    payload = [cluster_to_dict(c) for c in ordered]
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def cluster_path(match_id: str, root: str | Path = Path("data/clusters")) -> Path:
    """``data/clusters/{match_id}.json`` (SPEC §1 layout)."""
    return Path(root) / f"{match_id}.json"


def write_clusters_json(
    clusters: Iterable[Cluster], match_id: str, root: str | Path = Path("data/clusters")
) -> Path:
    """Write a match's clusters to ``data/clusters/{match_id}.json`` deterministically."""
    path = cluster_path(match_id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(clusters_to_json(clusters), encoding="utf-8")
    return path
