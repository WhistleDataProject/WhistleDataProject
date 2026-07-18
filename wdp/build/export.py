"""Publication export — Parquet + dataset docs behind the SPEC §11 allowlist.

SPEC §8 step 3 / §11 (publication boundary): ``wdp build`` exports a subset of the
internal DuckDB store into ``dist/data/`` for redistribution under CC BY 4.0. Only
**value-add** tables (incidents, participants, citations, attributions, assessments,
coverage_density) plus **minimal match framing** (teams, date, stage, referee crew)
are published. API-derived spine data — football-data.org / API-Football match and
entity IDs, competition/season/status/venue/score fields — is internal build input
only and **never reaches dist/**.

The boundary is an *allowlist*, not a blocklist (:data:`PUBLISH_ALLOWLIST`): each
publishable table names the exact columns that may be exported, in a fixed order.
Any column present in the DuckDB schema but absent from a table's allowlist is
*forbidden* (:func:`forbidden_columns`) and asserted absent from the written
Parquet — so adding a spine column to the internal schema can never silently leak
(``tests/test_export_allowlist.py``).

Determinism (SPEC §10, M5 box 1): every table is written ``ORDER BY ALL`` (a total,
input-only order) and the README/LICENSE are static text, so ``wdp build`` twice
produces a byte-identical ``dist/`` (``tests/test_build_determinism.py``).
"""

from __future__ import annotations

from pathlib import Path

import duckdb

#: Publication boundary (SPEC §11). Maps each publishable table to the exact,
#: ordered tuple of columns that may leave the build for ``dist/``. Everything
#: else in the internal schema is forbidden by construction. Ordering is fixed so
#: the ``ORDER BY ALL`` export is deterministic and the schema doc is stable.
PUBLISH_ALLOWLIST: dict[str, tuple[str, ...]] = {
    # Minimal match framing only — teams, date, stage (SPEC §11). The API-derived
    # spine columns (fd_match_id, *_fd_id, competition_*, season, status, matchday,
    # venue, score_*, lineups_available) are intentionally excluded.
    "matches": (
        "match_id",
        "utc_date",
        "stage",
        "group_name",
        "home_team_id",
        "home_team_name",
        "home_team_tla",
        "away_team_id",
        "away_team_name",
        "away_team_tla",
    ),
    # Referee crew (SPEC §11). fd_id is the football-data.org referee id — excluded.
    "referees": (
        "match_id",
        "ref_seq",
        "name",
        "role",
        "nationality",
    ),
    # Value-add tables below — every column is publishable.
    "incidents": (
        "incident_id",
        "match_id",
        "type",
        "period",
        "minute",
        "added",
        "var_involved",
        "on_field_decision",
        "final_decision",
        "overturned",
        "status",
        "approved_by",
        "ruleset_version",
        "attestations",
        "independent_chains",
        "tier",
    ),
    "participants": (
        "incident_id",
        "participant_seq",
        "role",
        "player",
        "team",
    ),
    "citations": (
        "citation_id",
        "incident_id",
        "claim_id",
        "role",
        "supports",
        "quote_or_locator",
    ),
    "assessments": (
        "incident_id",
        "source_id",
        "verdict",
        "quote_or_locator",
        "url",
    ),
    "attributions": (
        "incident_id",
        "match_id",
        "incident_type",
        "team",
        "direction",
        "ruleset_version",
    ),
    "coverage_density": (
        "match_id",
        "n_clusters",
        "n_claims",
        "n_sources",
        "sources",
        "mean_attestations_per_cluster",
        "quorum_share",
    ),
}

#: Publishable tables, in export order (stable for reporting / the README).
PUBLISHED_TABLES: tuple[str, ...] = tuple(PUBLISH_ALLOWLIST)

#: One-line provenance per published table for the dataset README (SPEC §11
#: "per-table provenance table").
_PROVENANCE: dict[str, str] = {
    "matches": (
        "Minimal match framing (teams, date, stage) from openfootball (public "
        "domain) + own FIFA scraping. API-derived spine columns excluded."
    ),
    "referees": (
        "Match officials (referee crew). football-data.org internal ids excluded."
    ),
    "incidents": "Canonical incidents — project review of cited press claims (value-add).",
    "participants": "Players/teams involved in each incident (value-add).",
    "citations": "Source citations supporting each incident (value-add).",
    "assessments": "Correctness assessments — attributed opinions of cited sources (see disclaimer).",
    "attributions": "FAVOURS/AGAINST — computed by rules/attribution.yaml (ruleset_version stamped).",
    "coverage_density": "Per-match coverage statistics — derived (value-add).",
}

#: Verbatim assessments disclaimer required by SPEC §11.
ASSESSMENTS_DISCLAIMER = (
    "Correctness assessments are attributed opinions of the cited sources, "
    "not claims by the project."
)


class AllowlistViolation(RuntimeError):
    """A Parquet export carried a column outside its publication allowlist."""


def _schema_columns(con: duckdb.DuckDBPyConnection, table: str) -> list[str]:
    """Column names of ``table`` in the live DuckDB schema, in definition order."""
    return [row[1] for row in con.execute(f"PRAGMA table_info('{table}')").fetchall()]


def forbidden_columns(con: duckdb.DuckDBPyConnection) -> dict[str, set[str]]:
    """Per publishable table, the schema columns that must NOT reach ``dist/``.

    Forbidden = (columns in the internal DuckDB schema) − (the table's allowlist).
    Deriving this from the live schema (rather than a hand-kept blocklist) means a
    newly added spine column is forbidden automatically until it is explicitly
    allowlisted — the property ``tests/test_export_allowlist.py`` asserts.
    """
    out: dict[str, set[str]] = {}
    for table, allowed in PUBLISH_ALLOWLIST.items():
        out[table] = set(_schema_columns(con, table)) - set(allowed)
    return out


def _parquet_columns(con: duckdb.DuckDBPyConnection, path: Path) -> tuple[str, ...]:
    """Column names actually present in a written Parquet file (readback check)."""
    rows = con.execute(
        f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')"
    ).fetchall()
    return tuple(r[0] for r in rows)


def export_parquet(
    con: duckdb.DuckDBPyConnection, dist_data: Path
) -> dict[str, int]:
    """Write each publishable table to ``dist_data/<table>.parquet`` (SPEC §8 step 3).

    Selects exactly the allowlisted columns (spine data never selected), writes
    ``ORDER BY ALL`` for determinism, then reads the file back and asserts its
    columns equal the allowlist — a belt-and-braces guard against a leak.

    Returns a ``{table: row_count}`` map. Raises :class:`AllowlistViolation` if a
    written file's columns ever differ from its allowlist.
    """
    dist_data.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for table, cols in PUBLISH_ALLOWLIST.items():
        out = dist_data / f"{table}.parquet"
        col_list = ", ".join(cols)
        con.execute(
            f"COPY (SELECT {col_list} FROM {table} ORDER BY ALL) "
            f"TO '{out.as_posix()}' (FORMAT PARQUET)"
        )
        written = _parquet_columns(con, out)
        if written != cols:
            raise AllowlistViolation(
                f"{table}.parquet columns {written} != allowlist {cols}"
            )
        counts[table] = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return counts


def _readme_text(counts: dict[str, int], ruleset_version: str) -> str:
    """Dataset README with per-table provenance + the assessments disclaimer."""
    lines = [
        "# Whistle Data Project — published dataset",
        "",
        "Tournament-scoped audit of WC 2026 match officiating. The tables below are",
        "the **published** (CC BY 4.0) subset of the project's internal store. They",
        "carry value-add analysis plus minimal match framing only; API-derived spine",
        "data (football-data.org / API-Football match & entity ids, competition,",
        "season, status, venue, score) is internal build input and is **not** part of",
        "this dataset (SPEC §11 publication boundary).",
        "",
        "## License",
        "",
        "Licensed under **CC BY 4.0** — see `LICENSE`. Attribution: *Whistle Data",
        "Project*.",
        "",
        "## Assessments disclaimer",
        "",
        f"> {ASSESSMENTS_DISCLAIMER}",
        "",
        "## Tables (per-table provenance)",
        "",
        "| Table | Rows | Columns | Provenance |",
        "| --- | ---: | --- | --- |",
    ]
    for table in PUBLISHED_TABLES:
        cols = ", ".join(f"`{c}`" for c in PUBLISH_ALLOWLIST[table])
        rows = counts.get(table, 0)
        lines.append(f"| `{table}` | {rows} | {cols} | {_PROVENANCE[table]} |")
    lines += [
        "",
        f"Attribution ruleset version (attributions table): `{ruleset_version}`.",
        "",
        "All tables are Parquet, written in a fixed column order and sorted by all",
        "columns, so a rebuild from unchanged inputs is byte-identical (SPEC §10).",
        "",
    ]
    return "\n".join(lines)


def write_dataset_docs(
    dist_data: Path, counts: dict[str, int], ruleset_version: str
) -> None:
    """Write ``README.md`` (provenance + disclaimer) and the CC BY 4.0 ``LICENSE``."""
    dist_data.mkdir(parents=True, exist_ok=True)
    (dist_data / "README.md").write_text(
        _readme_text(counts, ruleset_version), encoding="utf-8"
    )
    (dist_data / "LICENSE").write_text(CC_BY_4_0, encoding="utf-8")


def export_dataset(
    con: duckdb.DuckDBPyConnection,
    dist_data: Path,
    *,
    ruleset_version: str,
) -> dict[str, int]:
    """Full publication step: Parquet export + README + LICENSE into ``dist_data``.

    Returns the ``{table: row_count}`` map from :func:`export_parquet`.
    """
    counts = export_parquet(con, dist_data)
    write_dataset_docs(dist_data, counts, ruleset_version)
    return counts


#: Creative Commons Attribution 4.0 International — canonical legal code, written to
#: ``dist/data/LICENSE`` (SPEC §11: dataset licensed CC BY 4.0). Static text so the
#: build stays deterministic.
CC_BY_4_0 = """Creative Commons Attribution 4.0 International (CC BY 4.0)

This dataset is licensed under the Creative Commons Attribution 4.0
International License. To view a copy of this license, visit
https://creativecommons.org/licenses/by/4.0/ or send a letter to Creative
Commons, PO Box 1866, Mountain View, CA 94042, USA.

Attribution: Whistle Data Project.

You are free to:

  Share — copy and redistribute the material in any medium or format.
  Adapt — remix, transform, and build upon the material for any purpose,
          even commercially.

The licensor cannot revoke these freedoms as long as you follow the license
terms.

Under the following terms:

  Attribution — You must give appropriate credit, provide a link to the
    license, and indicate if changes were made. You may do so in any
    reasonable manner, but not in any way that suggests the licensor endorses
    you or your use.

  No additional restrictions — You may not apply legal terms or technological
    measures that legally restrict others from doing anything the license
    permits.

Notices:

  You do not have to comply with the license for elements of the material in
  the public domain or where your use is permitted by an applicable exception
  or limitation.

  No warranties are given. The license may not give you all of the permissions
  necessary for your intended use. For example, other rights such as publicity,
  privacy, or moral rights may limit how you use the material.

The full legal code is available at:
https://creativecommons.org/licenses/by/4.0/legalcode
"""
