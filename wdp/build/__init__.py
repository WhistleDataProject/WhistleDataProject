"""Deterministic build (M5, SPEC §8): DuckDB rebuild + Layer 2 attribution.

``wdp build`` rebuilds ``build/wdp.duckdb`` from the committed text artifacts
(data/ + rules/) — a pure, idempotent function of its inputs (brief E5: DuckDB is
a build product, never committed). Two layers:

- **Layer 1 (facts)** — matches, referees, claims, clusters, shadow scores,
  canonical incidents, participants, citations, assessments
  (:mod:`wdp.build.loader`).
- **Layer 2 (derived)** — FAVOURS/AGAINST ``attributions``, computed from the
  incidents by the versioned ``rules/attribution.yaml`` with ``ruleset_version``
  stamped (:mod:`wdp.build.attribution`).

The M5-box-2 contract (``tests/test_attribution.py``): a rule change perturbs only
the derived table.
"""

from wdp.build.attribution import (
    Attribution,
    AttributionRules,
    MatchTeams,
    derive_attributions,
    load_attribution_rules,
)
from wdp.build.core import build_db, rebuild
from wdp.build.export import (
    ASSESSMENTS_DISCLAIMER,
    PUBLISH_ALLOWLIST,
    PUBLISHED_TABLES,
    AllowlistViolation,
    export_dataset,
    export_parquet,
    forbidden_columns,
    write_dataset_docs,
)
from wdp.build.loader import (
    DERIVED_TABLES,
    TABLES,
    all_snapshots,
    create_schema,
    open_db,
    table_snapshot,
)

__all__ = [
    "Attribution",
    "AttributionRules",
    "MatchTeams",
    "derive_attributions",
    "load_attribution_rules",
    "build_db",
    "rebuild",
    "ASSESSMENTS_DISCLAIMER",
    "PUBLISH_ALLOWLIST",
    "PUBLISHED_TABLES",
    "AllowlistViolation",
    "export_dataset",
    "export_parquet",
    "forbidden_columns",
    "write_dataset_docs",
    "DERIVED_TABLES",
    "TABLES",
    "all_snapshots",
    "create_schema",
    "open_db",
    "table_snapshot",
]
