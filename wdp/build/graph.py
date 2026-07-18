"""Kuzu graph projection — build/graph/ from the DuckDB store (SPEC §8 step 4).

After the DuckDB rebuild, ``wdp build`` projects the tables into a Kuzu property
graph under ``build/graph/`` for graph-shaped queries (referee → match → incident →
team relationships). Like the DuckDB file, the Kuzu database is a **build product,
never committed** (SPEC §1: ``/build/`` is gitignored; SPEC line "DuckDB and Kuzu
files are never committed"), so it is rebuilt from scratch each run.

Model:
  Nodes  — Match, Team, Referee, Incident, Source
  Rels   — (Match)-[HOME_TEAM|AWAY_TEAM]->(Team), (Referee)-[OFFICIATED]->(Match),
           (Incident)-[IN_MATCH]->(Match), (Incident)-[FAVOURS|AGAINST]->(Team),
           (Incident)-[ASSESSED]->(Source)

Rows are staged as Parquet via the DuckDB connection and bulk-loaded with Kuzu
``COPY``; every staging query is sorted so the projection is deterministic. The
projection reads the internal store (not the ``dist/`` allowlist), so it may
reference spine framing — it is never published.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb

# --- schema (DDL) ---------------------------------------------------------------

_NODE_DDL = (
    "CREATE NODE TABLE Match(match_id STRING, utc_date STRING, stage STRING, "
    "PRIMARY KEY(match_id))",
    "CREATE NODE TABLE Team(name STRING, tla STRING, PRIMARY KEY(name))",
    "CREATE NODE TABLE Referee(name STRING, role STRING, nationality STRING, "
    "PRIMARY KEY(name))",
    "CREATE NODE TABLE Incident(incident_id STRING, type STRING, minute INT64, "
    "tier STRING, PRIMARY KEY(incident_id))",
    "CREATE NODE TABLE Source(source_id STRING, PRIMARY KEY(source_id))",
)

_REL_DDL = (
    "CREATE REL TABLE HOME_TEAM(FROM Match TO Team)",
    "CREATE REL TABLE AWAY_TEAM(FROM Match TO Team)",
    "CREATE REL TABLE OFFICIATED(FROM Referee TO Match, ref_seq INT64, role STRING)",
    "CREATE REL TABLE IN_MATCH(FROM Incident TO Match)",
    "CREATE REL TABLE FAVOURS(FROM Incident TO Team)",
    "CREATE REL TABLE AGAINST(FROM Incident TO Team)",
    "CREATE REL TABLE ASSESSED(FROM Incident TO Source, verdict STRING)",
)

#: (kuzu table, staging SELECT) pairs, in load order — nodes before the rels that
#: reference them. Each SELECT is fully ordered for a deterministic projection.
_STAGES: tuple[tuple[str, str], ...] = (
    ("Match", "SELECT match_id, utc_date, stage FROM matches ORDER BY match_id"),
    (
        "Team",
        "SELECT name, max(tla) AS tla FROM ("
        "  SELECT home_team_name AS name, home_team_tla AS tla FROM matches"
        "  UNION ALL"
        "  SELECT away_team_name, away_team_tla FROM matches"
        ") WHERE name IS NOT NULL GROUP BY name ORDER BY name",
    ),
    (
        "Referee",
        "SELECT name, max(role) AS role, max(nationality) AS nationality "
        "FROM referees WHERE name IS NOT NULL GROUP BY name ORDER BY name",
    ),
    (
        "Incident",
        "SELECT incident_id, type, minute, tier FROM incidents ORDER BY incident_id",
    ),
    (
        "Source",
        "SELECT DISTINCT source_id FROM ("
        "  SELECT source_id FROM claims"
        "  UNION SELECT source_id FROM assessments"
        ") WHERE source_id IS NOT NULL ORDER BY source_id",
    ),
    (
        "HOME_TEAM",
        "SELECT match_id, home_team_name FROM matches "
        "WHERE home_team_name IS NOT NULL ORDER BY match_id",
    ),
    (
        "AWAY_TEAM",
        "SELECT match_id, away_team_name FROM matches "
        "WHERE away_team_name IS NOT NULL ORDER BY match_id",
    ),
    (
        "OFFICIATED",
        "SELECT name, match_id, ref_seq, role FROM referees "
        "WHERE name IS NOT NULL ORDER BY match_id, ref_seq",
    ),
    (
        "IN_MATCH",
        "SELECT incident_id, match_id FROM incidents ORDER BY incident_id",
    ),
    (
        "FAVOURS",
        "SELECT incident_id, team FROM attributions "
        "WHERE direction = 'FAVOURS' ORDER BY incident_id, team",
    ),
    (
        "AGAINST",
        "SELECT incident_id, team FROM attributions "
        "WHERE direction = 'AGAINST' ORDER BY incident_id, team",
    ),
    (
        "ASSESSED",
        "SELECT incident_id, source_id, verdict FROM assessments "
        "ORDER BY incident_id, source_id",
    ),
)


def project_graph(con: duckdb.DuckDBPyConnection, graph_dir: Path) -> dict[str, int]:
    """Rebuild the Kuzu graph at ``graph_dir`` from the DuckDB store ``con``.

    Returns a ``{table: row_count}`` map (nodes + rels). Raises ``ImportError`` if
    the optional ``kuzu`` dependency is not installed — callers that want the build
    to survive without it should catch that.
    """
    import kuzu  # local import: kuzu is only needed for this step

    graph_dir = Path(graph_dir)
    if graph_dir.exists():
        shutil.rmtree(graph_dir)
    graph_dir.parent.mkdir(parents=True, exist_ok=True)

    stage_dir = graph_dir.parent / "_graph_stage"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    db = kuzu.Database(str(graph_dir))
    kc = kuzu.Connection(db)
    try:
        for ddl in (*_NODE_DDL, *_REL_DDL):
            kc.execute(ddl)

        counts: dict[str, int] = {}
        for table, query in _STAGES:
            stage = stage_dir / f"{table}.parquet"
            con.execute(
                f"COPY ({query}) TO '{stage.as_posix()}' (FORMAT PARQUET)"
            )
            kc.execute(f"COPY {table} FROM '{stage.as_posix()}'")
            counts[table] = con.execute(f"SELECT count(*) FROM ({query})").fetchone()[0]
    finally:
        # Kuzu holds the db files open on some platforms; drop refs before cleanup.
        kc = None  # noqa: F841
        db = None  # noqa: F841
        shutil.rmtree(stage_dir, ignore_errors=True)
    return counts
