"""Clustering package: group a match's claims into candidate incidents (SPEC §5).

Public surface (see :mod:`wdp.cluster.core`):
- :func:`type_group` — collapse an ``IncidentType`` into a cluster type group.
- :func:`minute_bucket` / :func:`cluster_key` — the deterministic key primitives.
- :class:`Cluster` and :func:`cluster` — form clusters over a match's claims.
"""

from __future__ import annotations

from wdp.cluster.core import (
    TOLERANCE,
    Cluster,
    cluster,
    cluster_key,
    effective_minute,
    minute_bucket,
    type_group,
)

__all__ = [
    "TOLERANCE",
    "Cluster",
    "cluster",
    "cluster_key",
    "effective_minute",
    "minute_bucket",
    "type_group",
]
