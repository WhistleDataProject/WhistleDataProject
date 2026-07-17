"""Extraction providers + consensus (SPEC §6). Public API for the CLI + review UI.

``extract(claims_in_cluster, spine_context) -> IncidentDraft`` (per provider), a
strict-JSON-Schema draft contract (SPEC §3.7), and an informational consensus
comparator (SPEC §6, gates nothing in v1).
"""

from wdp.extract.consensus import ConsensusReport, FieldDiff, compare
from wdp.extract.draft import (
    IncidentDraft,
    SchemaValidationError,
    is_schema_valid,
    schema_errors,
    validate_draft,
)
from wdp.extract.providers import (
    ALLOWED_TYPES,
    DEFAULT_EXTRACTORS,
    PROVIDERS,
    ExtractionError,
    Provider,
    build_providers,
    get_extractor_names,
    parse_extractors,
)
from wdp.extract.store import (
    ClusterExtraction,
    MatchExtraction,
    write_extraction,
)

__all__ = [
    "ConsensusReport",
    "FieldDiff",
    "compare",
    "IncidentDraft",
    "SchemaValidationError",
    "is_schema_valid",
    "schema_errors",
    "validate_draft",
    "ALLOWED_TYPES",
    "DEFAULT_EXTRACTORS",
    "PROVIDERS",
    "ExtractionError",
    "Provider",
    "build_providers",
    "get_extractor_names",
    "parse_extractors",
    "ClusterExtraction",
    "MatchExtraction",
    "write_extraction",
]
