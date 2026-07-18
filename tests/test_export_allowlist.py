"""Publication allowlist — no spine column ever reaches dist/ (M5 box 4, SPEC §11).

Acceptance (PLAN S20 / MILESTONES M5 box 4):
- every exported ``dist/data/<table>.parquet`` carries EXACTLY its allowlisted
  columns, in the declared order;
- every column present in the internal DuckDB schema but absent from a table's
  allowlist (the forbidden set — API-derived spine ids, competition/season/status/
  venue/score fields) is absent from every published Parquet;
- only the value-add + framing tables are published (internal-only tables like
  claims / scored_clusters are never written to dist/);
- the dataset README carries the verbatim assessments disclaimer and the CC BY 4.0
  license, and a LICENSE file is written.

Offline (SPEC §10): assembled from committed fixtures + rules, no network.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb
import pytest

from wdp.build import (
    ASSESSMENTS_DISCLAIMER,
    PUBLISH_ALLOWLIST,
    PUBLISHED_TABLES,
    build_db,
    export_dataset,
    forbidden_columns,
    open_db,
)
from wdp.entities import EntityResolver

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
DATA = ROOT / "data"
GOLDEN_MATCHES = ["fd537409", "fd537369"]

#: Spine / API-derived columns that MUST never be published, whatever the
#: allowlist happens to contain — an independent, hand-named backstop.
KNOWN_SPINE_COLUMNS = {
    "fd_match_id",
    "fd_id",
    "home_team_fd_id",
    "away_team_fd_id",
    "competition_code",
    "competition_name",
    "season",
    "matchday",
    "venue",
    "score_winner",
    "score_duration",
    "lineups_available",
}


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    """A committed-style data/ root from the golden fixtures (non-empty value-add)."""
    root = tmp_path / "data"
    for m in GOLDEN_MATCHES:
        (root / "spine").mkdir(parents=True, exist_ok=True)
        (root / "claims" / m).mkdir(parents=True, exist_ok=True)
        (root / "incidents").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DATA / "spine" / f"{m}.json", root / "spine" / f"{m}.json")
        shutil.copyfile(
            FIXTURES / m / "golden" / "claims.jsonl",
            root / "claims" / m / "claims.jsonl",
        )
        shutil.copyfile(
            FIXTURES / m / "golden" / "incidents.yaml",
            root / "incidents" / f"{m}.yaml",
        )
    return root


@pytest.fixture
def built(data_root: Path):
    """(con, dist_data) — a populated DuckDB store exported to a temp dist/data."""
    con = open_db(":memory:")
    build_db(con, data_root=data_root, resolver=EntityResolver.load())
    dist_data = data_root.parent / "dist" / "data"
    export_dataset(con, dist_data, ruleset_version="test.0.0")
    yield con, dist_data
    con.close()


def _parquet_columns(path: Path) -> list[str]:
    c = duckdb.connect()
    try:
        return [
            r[0]
            for r in c.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')"
            ).fetchall()
        ]
    finally:
        c.close()


def test_every_parquet_matches_its_allowlist_exactly(built):
    """Each published Parquet has exactly the allowlisted columns, in order."""
    _, dist_data = built
    for table, allowed in PUBLISH_ALLOWLIST.items():
        path = dist_data / f"{table}.parquet"
        assert path.is_file(), f"{table}.parquet not exported"
        assert tuple(_parquet_columns(path)) == allowed


def test_forbidden_columns_never_leak(built):
    """No column outside a table's allowlist appears in its published Parquet."""
    con, dist_data = built
    forbidden = forbidden_columns(con)
    for table, cols in forbidden.items():
        published = set(_parquet_columns(dist_data / f"{table}.parquet"))
        leaked = published & cols
        assert not leaked, f"{table}.parquet leaked forbidden columns: {leaked}"


def test_known_spine_columns_are_forbidden_and_absent(built):
    """The hand-named spine columns are in the forbidden set and in no Parquet."""
    con, dist_data = built
    all_forbidden = set().union(*forbidden_columns(con).values())
    # matches + referees carry the spine columns; they must be classified forbidden.
    assert KNOWN_SPINE_COLUMNS <= all_forbidden

    for table in PUBLISHED_TABLES:
        published = set(_parquet_columns(dist_data / f"{table}.parquet"))
        assert not (published & KNOWN_SPINE_COLUMNS), (
            f"{table}.parquet published a known spine column"
        )


def test_only_allowlisted_tables_are_published(built):
    """Internal-only tables (claims, clusters, scored_clusters, ...) are not in dist/."""
    _, dist_data = built
    parquets = {p.stem for p in dist_data.glob("*.parquet")}
    assert parquets == set(PUBLISH_ALLOWLIST)
    for internal in ("claims", "clusters", "scored_clusters", "coverage_tier_counts"):
        assert internal not in parquets


def test_dataset_docs_carry_disclaimer_and_license(built):
    """README states the assessments disclaimer + CC BY 4.0; LICENSE is written."""
    _, dist_data = built
    readme = (dist_data / "README.md").read_text(encoding="utf-8")
    assert ASSESSMENTS_DISCLAIMER in readme
    assert "CC BY 4.0" in readme
    # per-table provenance: every published table appears in the README.
    for table in PUBLISHED_TABLES:
        assert f"`{table}`" in readme

    license_text = (dist_data / "LICENSE").read_text(encoding="utf-8")
    assert "Creative Commons Attribution 4.0" in license_text
