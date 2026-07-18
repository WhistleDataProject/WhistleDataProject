"""Layer 1 DuckDB rebuild — the deterministic canonical store (SPEC §8 step 1).

``wdp build`` rebuilds ``build/wdp.duckdb`` from the committed text artifacts
(data/ + rules/) — claims, clusters, shadow scores, canonical incidents, the
match spine, and assessments. DuckDB is a **build product, never committed** (brief
E5): local and Actions runs are interchangeable because the database is a pure
function of the committed inputs.

This module owns the Layer 1 (fact) tables only. Layer 2 FAVOURS/AGAINST is
derived separately (:mod:`wdp.build.attribution`) and loaded on top, so a rule
change never perturbs anything here — the M5-box-2 determinism contract.

Everything is inserted in a stable, sorted order so a rebuild from the same inputs
is reproducible. Spine columns (API-derived) live here for internal querying; the
publication allowlist that keeps them out of ``dist/`` is a later step (S20, T5.3).
"""

from __future__ import annotations

import duckdb

from wdp.build.attribution import Attribution, MatchTeams
from wdp.canon.core import Assessment, Incident
from wdp.claim import Claim
from wdp.entities import EntityResolver
from wdp.score.core import MatchScore

_SCHEMA = """
CREATE TABLE matches (
    match_id         TEXT PRIMARY KEY,
    fd_match_id      BIGINT,
    competition_code TEXT,
    competition_name TEXT,
    season           BIGINT,
    utc_date         TEXT,
    status           TEXT,
    stage            TEXT,
    matchday         INTEGER,
    group_name       TEXT,
    venue            TEXT,
    home_team_id     TEXT,
    home_team_fd_id  BIGINT,
    home_team_name   TEXT,
    home_team_tla    TEXT,
    away_team_id     TEXT,
    away_team_fd_id  BIGINT,
    away_team_name   TEXT,
    away_team_tla    TEXT,
    score_winner     TEXT,
    score_duration   TEXT,
    lineups_available BOOLEAN
);
CREATE TABLE referees (
    match_id    TEXT,
    ref_seq     INTEGER,
    fd_id       BIGINT,
    name        TEXT,
    role        TEXT,
    nationality TEXT
);
CREATE TABLE claims (
    claim_id       TEXT PRIMARY KEY,
    match_id       TEXT,
    source_id      TEXT,
    incident_type  TEXT,
    period         INTEGER,
    minute         INTEGER,
    added          INTEGER,
    description    TEXT,
    url            TEXT,
    archived_url   TEXT,
    archive_status TEXT
);
CREATE TABLE clusters (
    cluster_key   TEXT PRIMARY KEY,
    match_id      TEXT,
    type_group    TEXT,
    period        INTEGER,
    anchor_minute INTEGER,
    minute_bucket TEXT,
    n_claims      INTEGER
);
CREATE TABLE scored_clusters (
    cluster_key       TEXT PRIMARY KEY,
    match_id          TEXT,
    type_group        TEXT,
    period            INTEGER,
    anchor_minute     INTEGER,
    tier              TEXT,
    attestations      INTEGER,
    independent_chains INTEGER,
    quorum_met        BOOLEAN,
    field_agreement   DOUBLE,
    spine_consistent  BOOLEAN,
    sources           TEXT
);
CREATE TABLE coverage_density (
    match_id                      TEXT PRIMARY KEY,
    n_clusters                    INTEGER,
    n_claims                      INTEGER,
    n_sources                     INTEGER,
    sources                       TEXT,
    mean_attestations_per_cluster DOUBLE,
    quorum_share                  DOUBLE
);
CREATE TABLE coverage_tier_counts (
    match_id TEXT,
    tier     TEXT,
    n        INTEGER
);
CREATE TABLE incidents (
    incident_id       TEXT PRIMARY KEY,
    match_id          TEXT,
    type              TEXT,
    period            INTEGER,
    minute            INTEGER,
    added             INTEGER,
    var_involved      BOOLEAN,
    on_field_decision TEXT,
    final_decision    TEXT,
    overturned        BOOLEAN,
    status            TEXT,
    approved_by       TEXT,
    ruleset_version   TEXT,
    attestations      INTEGER,
    independent_chains INTEGER,
    tier              TEXT
);
CREATE TABLE participants (
    incident_id     TEXT,
    participant_seq INTEGER,
    role            TEXT,
    player          TEXT,
    team            TEXT
);
CREATE TABLE citations (
    citation_id      TEXT PRIMARY KEY,
    incident_id      TEXT,
    claim_id         TEXT,
    role             TEXT,
    supports         TEXT,
    quote_or_locator TEXT
);
CREATE TABLE assessments (
    incident_id      TEXT,
    source_id        TEXT,
    verdict          TEXT,
    quote_or_locator TEXT,
    url              TEXT
);
CREATE TABLE attributions (
    incident_id     TEXT,
    match_id        TEXT,
    incident_type   TEXT,
    team            TEXT,
    direction       TEXT,
    ruleset_version TEXT
);
"""

#: Every table the rebuild creates, in a stable order (for reporting / snapshots).
TABLES = (
    "matches",
    "referees",
    "claims",
    "clusters",
    "scored_clusters",
    "coverage_density",
    "coverage_tier_counts",
    "incidents",
    "participants",
    "citations",
    "assessments",
    "attributions",
)

#: The derived (Layer 2) tables — a rule change may touch only these (M5 box 2).
DERIVED_TABLES = ("attributions",)


def create_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all Layer 1 + derived tables on a fresh connection."""
    con.execute(_SCHEMA)


def open_db(path: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """Open a connection with the full schema created."""
    con = duckdb.connect(path)
    create_schema(con)
    return con


# --- spine -> matches + referees + opponent-resolution identities ------------


def _team_block(spine: dict, key: str, resolver: EntityResolver) -> dict:
    """Flatten a spine ``home_team`` / ``away_team`` block + its canonical id."""
    team = spine.get(key) or {}
    name = team.get("name")
    resolved = resolver.resolve_team(name) if name else None
    return {
        "id": str(resolved) if resolved else None,
        "fd_id": team.get("fd_id"),
        "name": name,
        "tla": team.get("tla"),
    }


def match_teams_from_spine(spine: dict, resolver: EntityResolver) -> MatchTeams:
    """Build the two-team identity map opponent resolution uses (SPEC §8 step 2).

    Each team's canonical label is its resolved id when the name resolves, else the
    name. Every recognised identifier (id, name, tla, fd_id) maps back to that
    label, so a participant carrying an id *or* a raw name resolves to a side.
    """
    home = _team_block(spine, "home_team", resolver)
    away = _team_block(spine, "away_team", resolver)
    home_label = home["id"] or home["name"] or "home"
    away_label = away["id"] or away["name"] or "away"
    identities: dict[str, str] = {}
    for block, label in ((home, home_label), (away, away_label)):
        for field in ("id", "name", "tla", "fd_id"):
            val = block.get(field)
            if val is not None:
                identities[str(val)] = label
    return MatchTeams(
        match_id=spine["match_id"],
        labels=(home_label, away_label),
        identities=identities,
    )


def load_matches(
    con: duckdb.DuckDBPyConnection,
    spines: list[dict],
    *,
    resolver: EntityResolver,
) -> dict[str, MatchTeams]:
    """Insert the ``matches`` + ``referees`` rows; return per-match team identities."""
    match_teams: dict[str, MatchTeams] = {}
    match_rows = []
    ref_rows = []
    for spine in sorted(spines, key=lambda s: s["match_id"]):
        mid = spine["match_id"]
        home = _team_block(spine, "home_team", resolver)
        away = _team_block(spine, "away_team", resolver)
        score = spine.get("score") or {}
        match_rows.append(
            [
                mid,
                spine.get("fd_match_id"),
                spine.get("competition_code"),
                spine.get("competition_name"),
                spine.get("season"),
                spine.get("utc_date"),
                spine.get("status"),
                spine.get("stage"),
                spine.get("matchday"),
                spine.get("group"),
                spine.get("venue"),
                home["id"], home["fd_id"], home["name"], home["tla"],
                away["id"], away["fd_id"], away["name"], away["tla"],
                score.get("winner"),
                score.get("duration"),
                spine.get("lineups_available", False),
            ]
        )
        for seq, ref in enumerate(spine.get("referees") or []):
            ref_rows.append(
                [mid, seq, ref.get("fd_id"), ref.get("name"),
                 ref.get("role"), ref.get("nationality")]
            )
        match_teams[mid] = match_teams_from_spine(spine, resolver)

    if match_rows:
        con.executemany(
            "INSERT INTO matches VALUES (" + ",".join(["?"] * 22) + ")", match_rows
        )
    if ref_rows:
        con.executemany("INSERT INTO referees VALUES (?, ?, ?, ?, ?, ?)", ref_rows)
    return match_teams


# --- claims ------------------------------------------------------------------


def load_claims(con: duckdb.DuckDBPyConnection, claims: list[Claim]) -> None:
    """Insert immutable claims (SPEC §3.2), ordered by ``claim_id``."""
    rows = [
        [
            c.claim_id, c.match_id, c.source_id, c.incident_type.value,
            c.minute.period, c.minute.minute, c.minute.added,
            c.description, c.url, c.archived_url, c.archive_status,
        ]
        for c in sorted(claims, key=lambda c: c.claim_id)
    ]
    if rows:
        con.executemany(
            "INSERT INTO claims VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows
        )


# --- clusters + shadow scores ------------------------------------------------


def load_clusters(con: duckdb.DuckDBPyConnection, clusters: list[dict]) -> None:
    """Insert candidate clusters (data/clusters/{match}.json), by ``cluster_key``."""
    rows = [
        [
            cl["cluster_key"], cl["match_id"], cl["type_group"], cl["period"],
            cl["anchor_minute"], cl.get("minute_bucket"), len(cl.get("claim_ids", [])),
        ]
        for cl in sorted(clusters, key=lambda cl: cl["cluster_key"])
    ]
    if rows:
        con.executemany("INSERT INTO clusters VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


def load_scores(con: duckdb.DuckDBPyConnection, scores: list[MatchScore]) -> None:
    """Insert shadow scores: scored clusters + coverage density (SPEC §3.4/§8)."""
    sc_rows, cd_rows, tier_rows = [], [], []
    for ms in sorted(scores, key=lambda m: m.match_id):
        for sc in sorted(ms.clusters, key=lambda s: s.cluster_key):
            ev = sc.evidence
            sc_rows.append(
                [
                    sc.cluster_key, ms.match_id, sc.type_group, sc.period,
                    sc.anchor_minute, ev.tier, ev.attestations, ev.independent_chains,
                    ev.quorum_met, ev.field_agreement, ev.spine_consistent,
                    ",".join(sc.sources),
                ]
            )
        cd = ms.coverage_density
        cd_rows.append(
            [
                cd.match_id, cd.n_clusters, cd.n_claims, cd.n_sources,
                ",".join(cd.sources), cd.mean_attestations_per_cluster, cd.quorum_share,
            ]
        )
        for tier in sorted(cd.tier_counts):
            tier_rows.append([cd.match_id, tier, cd.tier_counts[tier]])

    if sc_rows:
        con.executemany(
            "INSERT INTO scored_clusters VALUES (" + ",".join(["?"] * 12) + ")", sc_rows
        )
    if cd_rows:
        con.executemany(
            "INSERT INTO coverage_density VALUES (?, ?, ?, ?, ?, ?, ?)", cd_rows
        )
    if tier_rows:
        con.executemany("INSERT INTO coverage_tier_counts VALUES (?, ?, ?)", tier_rows)


# --- canonical incidents + participants + citations --------------------------


def load_incidents(con: duckdb.DuckDBPyConnection, incidents: list[Incident]) -> None:
    """Insert canonical incidents with their participants + citations (SPEC §3.4)."""
    inc_rows, part_rows, cit_rows = [], [], []
    for inc in sorted(incidents, key=lambda i: i.incident_id):
        inc_rows.append(
            [
                inc.incident_id, inc.match_id, inc.type,
                inc.minute.period, inc.minute.minute, inc.minute.added,
                inc.var_involved, inc.on_field_decision, inc.final_decision,
                inc.overturned, inc.status, inc.approved_by, inc.ruleset_version,
                inc.evidence.attestations, inc.evidence.independent_chains,
                inc.evidence.tier,
            ]
        )
        for seq, p in enumerate(inc.participants):
            part_rows.append([inc.incident_id, seq, p.role, p.player, p.team])
        for cit in sorted(inc.citations, key=lambda c: c.citation_id):
            cit_rows.append(
                [
                    cit.citation_id, inc.incident_id, cit.claim_id, cit.role,
                    cit.supports, cit.quote_or_locator,
                ]
            )
    if inc_rows:
        con.executemany(
            "INSERT INTO incidents VALUES (" + ",".join(["?"] * 16) + ")", inc_rows
        )
    if part_rows:
        con.executemany("INSERT INTO participants VALUES (?, ?, ?, ?, ?)", part_rows)
    if cit_rows:
        con.executemany("INSERT INTO citations VALUES (?, ?, ?, ?, ?, ?)", cit_rows)


def load_assessments(
    con: duckdb.DuckDBPyConnection, assessments: list[Assessment]
) -> None:
    """Insert source assessments (SPEC §3.6) — read side-by-side, never aggregated."""
    rows = [
        [a.incident_id, a.source_id, a.verdict, a.quote_or_locator, a.url]
        for a in sorted(assessments, key=lambda a: (a.incident_id, a.source_id))
    ]
    if rows:
        con.executemany("INSERT INTO assessments VALUES (?, ?, ?, ?, ?)", rows)


# --- derived (Layer 2) -------------------------------------------------------


def load_attributions(
    con: duckdb.DuckDBPyConnection, attributions: list[Attribution]
) -> None:
    """Insert the derived FAVOURS/AGAINST rows (already deterministically ordered)."""
    rows = [
        [a.incident_id, a.match_id, a.incident_type, a.team, a.direction,
         a.ruleset_version]
        for a in attributions
    ]
    if rows:
        con.executemany("INSERT INTO attributions VALUES (?, ?, ?, ?, ?, ?)", rows)


# --- snapshot (determinism / partition testing) ------------------------------


def table_snapshot(
    con: duckdb.DuckDBPyConnection, table: str
) -> list[tuple]:
    """Return all rows of ``table`` in a stable, content-sorted order.

    Used by the determinism / "only derived tables differ" checks: two rebuilds
    compared table-by-table on their sorted row sets, independent of insert order.
    """
    rows = con.execute(f"SELECT * FROM {table}").fetchall()
    return sorted(rows, key=lambda r: tuple("" if v is None else str(v) for v in r))


def all_snapshots(con: duckdb.DuckDBPyConnection) -> dict[str, list[tuple]]:
    """Content snapshot of every table (:data:`TABLES`)."""
    return {t: table_snapshot(con, t) for t in TABLES}
