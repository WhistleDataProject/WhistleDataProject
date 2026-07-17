"""Review UI part 1 — queue view (SPEC §7, M4 box 2).

Acceptance (S15): the queue renders fixture clusters tier-ordered (C first) with
quotes + archive links. Offline (SPEC §10): data comes from the golden fixture
(fd537409) via the minimal DuckDB loader (PLAN A6); no server is bound — the
Starlette TestClient drives the ASGI app in-process.
"""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from wdp.review import create_app, load_review_match
from wdp.review.data import ReviewCluster, ReviewMatch
from wdp.review.db import build_db, queue_rows

FIXTURE = "fd537409"


def client() -> TestClient:
    return TestClient(create_app(FIXTURE))


# --- data / DuckDB loader (PLAN A6) ------------------------------------------


def test_load_review_match_has_clusters_and_tiers():
    review = load_review_match(FIXTURE)
    assert review.match_id == FIXTURE
    assert review.clusters, "fixture should yield candidate clusters"
    assert all(c.tier in {"A", "B", "C"} for c in review.clusters)


def test_duckdb_queue_is_tier_c_first():
    review = load_review_match(FIXTURE)
    con = build_db(review)
    try:
        rows = queue_rows(con)
    finally:
        con.close()
    ranks = [r.tier_rank for r in rows]
    assert ranks == sorted(ranks), "queue must be ordered least-certain (C) first"
    # C(0) must precede B(1) which must precede A(2) wherever each appears.
    assert ranks[0] == min(ranks)


def test_duckdb_claims_authority_first_within_cluster():
    review = load_review_match(FIXTURE)
    con = build_db(review)
    try:
        rows = queue_rows(con)
    finally:
        con.close()
    for rc in rows:
        trusts = [cm.base_trust for cm in rc.claims]
        assert trusts == sorted(trusts)


# --- rendered queue view -----------------------------------------------------


def test_queue_page_renders_ok():
    resp = client().get("/")
    assert resp.status_code == 200
    assert "wdp review" in resp.text
    assert FIXTURE in resp.text


def test_queue_renders_clusters_tier_ordered():
    html = client().get("/").text
    # Each cluster section carries a tier-row-{A,B,C} class in queue order.
    tiers = re.findall(r'class="cluster tier-row-([ABC])"', html)
    assert tiers, "expected rendered cluster sections"
    rank = {"C": 0, "B": 1, "A": 2}
    ranks = [rank[t] for t in tiers]
    assert ranks == sorted(ranks), f"clusters not tier-ordered (C first): {tiers}"


def test_queue_shows_quotes_source_badges_and_archive_links():
    review = load_review_match(FIXTURE)
    html = client().get("/").text
    # A real quote from a fixture claim is rendered.
    sample_quote = review.clusters[0].claims[0].quote
    assert sample_quote and sample_quote in html
    # Source badges (source_id + trust label) appear.
    assert "guardian" in html
    assert ("crowd" in html) or ("press" in html) or ("authority" in html)
    # Archive links present (archived snapshot, or live-source fallback).
    assert ("archived ↗" in html) or ("source ↗" in html)


def test_healthz():
    assert client().get("/healthz").text == "ok"


def test_empty_match_renders_gracefully():
    def empty_loader(match_id: str) -> ReviewMatch:
        return ReviewMatch(
            match_id=match_id, home_team="X", away_team="Y", clusters=[]
        )

    app = create_app("nope", loader=empty_loader)
    resp = TestClient(app).get("/")
    assert resp.status_code == 200
    assert "No candidate clusters" in resp.text


def test_review_cluster_minute_label():
    rc = ReviewCluster(
        cluster_key="k",
        type_group="goal",
        period=2,
        anchor_minute=90,
        minute_bucket="2:90",
        tier="A",
        attestations=3,
        quorum_met=True,
        claims=[],
    )
    assert rc.tier_rank == 2
