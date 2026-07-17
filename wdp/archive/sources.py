"""Source-registry access (``rules/sources.yaml``, SPEC §2 / §6.3).

Press fetchers (bbc/guardian/espn) resolve their ``url_pattern`` from the
versioned registry rather than hard-coding it, so a pattern that gets verified
and updated in ``rules/sources.yaml`` takes effect without a code edit. Pattern
placeholders (``{bbc_live_id}``, ``{guardian_path}``, ``{espn_event_id}``, …)
are filled at fetch time from spine-derived identifiers (SPEC §2).
"""

from __future__ import annotations

from pathlib import Path

import yaml

#: Repo-root ``rules/sources.yaml`` (this file is wdp/archive/sources.py).
DEFAULT_SOURCES_PATH = Path(__file__).resolve().parents[2] / "rules" / "sources.yaml"


def load_sources(path: str | Path | None = None) -> dict[str, dict]:
    """Load ``rules/sources.yaml`` into a ``{source_id: entry}`` mapping."""
    path = Path(path) if path else DEFAULT_SOURCES_PATH
    data = yaml.safe_load(path.read_text()) or {}
    return {s["id"]: s for s in data.get("sources", [])}


def url_pattern_for(source_id: str, path: str | Path | None = None) -> str:
    """Return the raw ``url_pattern`` string for ``source_id``.

    Raises ``KeyError`` if the source is absent and ``ValueError`` if it carries
    no ``url_pattern`` (e.g. ``fifa_pdf``, discovered rather than templated).
    """
    sources = load_sources(path)
    if source_id not in sources:
        raise KeyError(f"source {source_id!r} not in {path or DEFAULT_SOURCES_PATH}")
    pattern = sources[source_id].get("url_pattern")
    if not pattern:
        raise ValueError(f"source {source_id!r} has no url_pattern")
    return pattern


def resolve_url(source_id: str, path: str | Path | None = None, **identifiers: object) -> str:
    """Resolve ``source_id``'s ``url_pattern``, filling placeholders with kwargs."""
    return url_pattern_for(source_id, path).format(**identifiers)
