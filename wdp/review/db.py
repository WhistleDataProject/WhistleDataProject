"""Minimal DuckDB loader for the review UI (PLAN A6, SPEC §7).

Brief 9.1 says the review UI queries "the local DuckDB", but the full
deterministic rebuild is M5 (T5.1). PLAN decision A6: M4 ships a MINIMAL DuckDB
loader (claims, clusters, spine) that T5.1 later extends. This is that loader —
it ingests an assembled :class:`~wdp.review.data.ReviewMatch` into in-memory
DuckDB tables and answers the queue query in SQL (tier C first, SPEC §7).

Keeping the queue query in SQL here means T5.1 can repoint it at the persisted
``build/wdp.duckdb`` without changing the UI.
"""

from __future__ import annotations

import duckdb

from wdp.review.data import ReviewCluster, ReviewMatch

_SCHEMA = """
CREATE TABLE clusters (
    cluster_key   TEXT PRIMARY KEY,
    type_group    TEXT,
    period        INTEGER,
    anchor_minute INTEGER,
    minute_bucket TEXT,
    tier          TEXT,
    tier_rank     INTEGER,
    attestations  INTEGER,
    quorum_met    BOOLEAN
);
CREATE TABLE claims (
    claim_id       TEXT PRIMARY KEY,
    cluster_key    TEXT,
    source_id      TEXT,
    base_trust     INTEGER,
    period         INTEGER,
    minute         INTEGER,
    added          INTEGER,
    incident_type  TEXT,
    quote          TEXT,
    description    TEXT,
    url            TEXT,
    archived_url   TEXT,
    archive_status TEXT
);
CREATE TABLE spine (match_id TEXT, home_team TEXT, away_team TEXT);
"""


def build_db(review: ReviewMatch) -> duckdb.DuckDBPyConnection:
    """Load a match's claims / clusters / spine into an in-memory DuckDB (A6)."""
    con = duckdb.connect(":memory:")
    con.execute(_SCHEMA)
    con.execute(
        "INSERT INTO spine VALUES (?, ?, ?)",
        [review.match_id, review.home_team, review.away_team],
    )
    for rc in review.clusters:
        con.execute(
            "INSERT INTO clusters VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                rc.cluster_key,
                rc.type_group,
                rc.period,
                rc.anchor_minute,
                rc.minute_bucket,
                rc.tier,
                rc.tier_rank,
                rc.attestations,
                rc.quorum_met,
            ],
        )
        for cm in rc.claims:
            con.execute(
                "INSERT INTO claims VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    cm.claim_id,
                    rc.cluster_key,
                    cm.source_id,
                    cm.base_trust,
                    cm.period,
                    cm.minute,
                    cm.added,
                    cm.incident_type,
                    cm.quote,
                    cm.description,
                    cm.url,
                    cm.archived_url,
                    cm.archive_status,
                ],
            )
    return con


def queue_rows(con: duckdb.DuckDBPyConnection) -> list[ReviewCluster]:
    """Return queue clusters tier-ordered (C first) via SQL (SPEC §7).

    Reconstructs :class:`ReviewCluster` objects (with their claims, authority-first)
    so the template renders straight from DuckDB output.
    """
    cluster_keys = [
        row[0]
        for row in con.execute(
            "SELECT cluster_key FROM clusters "
            "ORDER BY tier_rank, period, anchor_minute, cluster_key"
        ).fetchall()
    ]
    clusters: list[ReviewCluster] = []
    for key in cluster_keys:
        crow = con.execute(
            "SELECT cluster_key, type_group, period, anchor_minute, minute_bucket, "
            "tier, attestations, quorum_met FROM clusters WHERE cluster_key = ?",
            [key],
        ).fetchone()
        claim_rows = con.execute(
            "SELECT claim_id, source_id, base_trust, period, minute, added, "
            "incident_type, quote, description, url, archived_url, archive_status "
            "FROM claims WHERE cluster_key = ? "
            "ORDER BY base_trust, period, minute, claim_id",
            [key],
        ).fetchall()
        clusters.append(
            ReviewCluster.model_validate(
                {
                    "cluster_key": crow[0],
                    "type_group": crow[1],
                    "period": crow[2],
                    "anchor_minute": crow[3],
                    "minute_bucket": crow[4],
                    "tier": crow[5],
                    "attestations": crow[6],
                    "quorum_met": crow[7],
                    "claims": [
                        {
                            "claim_id": r[0],
                            "source_id": r[1],
                            "base_trust": r[2],
                            "period": r[3],
                            "minute": r[4],
                            "added": r[5],
                            "incident_type": r[6],
                            "quote": r[7],
                            "description": r[8],
                            "url": r[9],
                            "archived_url": r[10],
                            "archive_status": r[11],
                        }
                        for r in claim_rows
                    ],
                }
            )
        )
    return clusters
