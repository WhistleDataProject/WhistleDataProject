"""Deterministic ``wdp build`` — rebuild build/wdp.duckdb from data/ + rules/.

SPEC §8: the build is a pure, idempotent function of the committed text artifacts.
This module discovers the corpus under a ``data_root`` (matches = the spine files),
reads each committed artifact, loads the Layer 1 tables (:mod:`wdp.build.loader`),
derives the Layer 2 ``attributions`` from the canonical incidents
(:mod:`wdp.build.attribution`), and returns the live DuckDB connection.

Determinism (SPEC §10, M5 box 2): nothing here reads the wall clock or the
filesystem order — matches are processed in ``match_id`` order and every loader
sorts its rows — so a rebuild from unchanged inputs is reproducible, and swapping
``rules/attribution.yaml`` moves only the derived table.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import duckdb

from wdp.build import loader
from wdp.build.attribution import (
    AttributionRules,
    derive_attributions,
    load_attribution_rules,
)
from wdp.canon.core import Assessment, Incident, read_assessments, read_incidents_yaml
from wdp.claim import Claim, read_claims_jsonl
from wdp.entities import EntityResolver
from wdp.score.core import MatchScore

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_ROOT = REPO_ROOT / "data"
DEFAULT_DB_PATH = REPO_ROOT / "build" / "wdp.duckdb"


@dataclass
class BuildInputs:
    """Everything a rebuild reads for one match (all committed, all deterministic)."""

    spine: dict
    claims: list[Claim]
    clusters: list[dict]
    score: MatchScore | None
    incidents: list[Incident]
    assessments: list[Assessment]


def _read_json(path: Path) -> dict | list | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def discover_match_ids(data_root: Path) -> list[str]:
    """Match ids = committed spine files, in sorted (deterministic) order."""
    spine_dir = data_root / "spine"
    if not spine_dir.is_dir():
        return []
    return sorted(p.stem for p in spine_dir.glob("*.json"))


def read_match_inputs(match_id: str, data_root: Path) -> BuildInputs:
    """Read one match's committed artifacts into a :class:`BuildInputs`."""
    spine = _read_json(data_root / "spine" / f"{match_id}.json") or {"match_id": match_id}

    claims_path = data_root / "claims" / match_id / "claims.jsonl"
    claims = read_claims_jsonl(claims_path) if claims_path.is_file() else []

    clusters = _read_json(data_root / "clusters" / f"{match_id}.json") or []

    score_raw = _read_json(data_root / "score" / f"{match_id}.json")
    score = MatchScore.model_validate(score_raw) if score_raw else None

    incidents = read_incidents_yaml(data_root / "incidents" / f"{match_id}.yaml")
    assessments = read_assessments(match_id, data_root / "assessments")

    return BuildInputs(
        spine=spine,
        claims=claims,
        clusters=clusters,
        score=score,
        incidents=incidents,
        assessments=assessments,
    )


def build_db(
    con: duckdb.DuckDBPyConnection,
    *,
    data_root: Path = DEFAULT_DATA_ROOT,
    resolver: EntityResolver | None = None,
    attribution_rules: AttributionRules | None = None,
) -> duckdb.DuckDBPyConnection:
    """Populate ``con`` (schema already created) from ``data_root`` + rules.

    Loads every Layer 1 table, then derives the Layer 2 ``attributions`` from the
    canonical incidents under ``attribution_rules`` (defaults to
    ``rules/attribution.yaml``). Returns ``con`` for chaining.
    """
    resolver = resolver or EntityResolver.load()
    rules = attribution_rules or load_attribution_rules()

    inputs = [read_match_inputs(mid, data_root) for mid in discover_match_ids(data_root)]

    spines = [i.spine for i in inputs]
    match_teams = loader.load_matches(con, spines, resolver=resolver)

    all_claims: list[Claim] = []
    all_clusters: list[dict] = []
    all_scores: list[MatchScore] = []
    all_incidents: list[Incident] = []
    all_assessments: list[Assessment] = []
    for i in inputs:
        all_claims.extend(i.claims)
        all_clusters.extend(i.clusters)
        if i.score is not None:
            all_scores.append(i.score)
        all_incidents.extend(i.incidents)
        all_assessments.extend(i.assessments)

    loader.load_claims(con, all_claims)
    loader.load_clusters(con, all_clusters)
    loader.load_scores(con, all_scores)
    loader.load_incidents(con, all_incidents)
    loader.load_assessments(con, all_assessments)

    attributions = derive_attributions(
        all_incidents, match_teams=match_teams, rules=rules
    )
    loader.load_attributions(con, attributions)
    return con


def rebuild(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    data_root: Path = DEFAULT_DATA_ROOT,
    resolver: EntityResolver | None = None,
    attribution_rules: AttributionRules | None = None,
) -> duckdb.DuckDBPyConnection:
    """Rebuild the persisted ``build/wdp.duckdb`` from scratch (SPEC §8 step 1-2).

    The database is a build product (brief E5): any existing file at ``db_path`` is
    replaced so the result is a pure function of the committed inputs. Pass
    ``:memory:`` for an ephemeral build (tests). Returns the open connection.
    """
    if str(db_path) != ":memory:":
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        if db_path.exists():
            db_path.unlink()
    con = loader.open_db(str(db_path))
    return build_db(
        con,
        data_root=data_root,
        resolver=resolver,
        attribution_rules=attribution_rules,
    )
