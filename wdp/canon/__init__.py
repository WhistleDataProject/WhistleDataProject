"""Canon package: canonical incidents from decisions + immutable claims (SPEC §3.4).

``wdp canon`` (M4 T4.7-T4.8) is the transform ``decisions + claims -> incidents``.
Public surface (see :mod:`wdp.canon.core`):

- :class:`Incident` / :class:`Citation` / :class:`IncidentParticipant` /
  :class:`IncidentEvidence` — the SPEC §3.4 incident shape.
- :class:`Assessment` / :func:`read_assessments` — SPEC §3.6, read side-by-side.
- :func:`build_match` / :func:`build_incidents` — build incidents from approvals.
- :func:`incident_id` / :func:`citation_id` — deterministic id minting.
- :func:`incidents_to_yaml` / :func:`read_incidents_yaml` — deterministic I/O.
"""

from __future__ import annotations

from wdp.canon.core import (
    Assessment,
    CanonError,
    Citation,
    Incident,
    IncidentEvidence,
    IncidentMinute,
    IncidentParticipant,
    assessments_path,
    build_incidents,
    build_match,
    citation_id,
    incident_id,
    incidents_to_yaml,
    read_assessments,
    read_incidents_yaml,
)

__all__ = [
    "Assessment",
    "CanonError",
    "Citation",
    "Incident",
    "IncidentEvidence",
    "IncidentMinute",
    "IncidentParticipant",
    "assessments_path",
    "build_incidents",
    "build_match",
    "citation_id",
    "incident_id",
    "incidents_to_yaml",
    "read_assessments",
    "read_incidents_yaml",
]
