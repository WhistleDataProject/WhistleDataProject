"""Cluster core: deterministic, order-independent clustering (SPEC §5, T3.1).

M3 acceptance box 2: ``cluster_key`` (and the whole clustering) is identical
across repeated runs AND across claim orderings — shuffling the input claims
yields identical keys and clusters. Plus: basic clusters form on the two fixture
golden claim sets, and every ``var_*`` type shares one group.
"""

import hashlib
import random
from pathlib import Path

from wdp.claim import IncidentType, read_claims_jsonl
from wdp.cluster import Cluster, cluster, cluster_key, minute_bucket, type_group

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _load(match_id: str):
    return read_claims_jsonl(FIXTURES / match_id / "golden" / "claims.jsonl")


# --- type grouping (SPEC §5) -------------------------------------------------


def test_all_var_types_share_one_group():
    var_types = [t for t in IncidentType if t.value.startswith("var_")]
    assert len(var_types) >= 3  # sanity: checks + overturns + no_change present
    groups = {type_group(t) for t in var_types}
    assert groups == {"var"}  # one VAR episode = one cluster (SPEC §5)


def test_natural_groups_for_non_var_types():
    assert type_group(IncidentType.GOAL) == "goal"
    # penalty award + outcome share one group (one penalty episode)
    assert (
        type_group(IncidentType.PENALTY_AWARDED)
        == type_group(IncidentType.PENALTY_SCORED)
        == type_group(IncidentType.PENALTY_MISSED)
        == type_group(IncidentType.PENALTY_SAVED)
        == "penalty"
    )
    assert (
        type_group(IncidentType.CARD_YELLOW)
        == type_group(IncidentType.CARD_RED)
        == type_group(IncidentType.CARD_SECOND_YELLOW)
        == "card"
    )
    assert type_group(IncidentType.SUBSTITUTION) == "substitution"
    assert type_group(IncidentType.OFFSIDE_FLAG) == "offside"
    # accepts the bare string value too
    assert type_group("var_overturn_goal_disallowed") == "var"


# --- cluster_key determinism (SPEC §5) ---------------------------------------


def test_cluster_key_matches_spec_recipe():
    bucket = minute_bucket(2, 63)
    payload = "fd537409|penalty|2:63"
    assert cluster_key("fd537409", "penalty", bucket) == hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()


def test_cluster_key_deterministic_and_field_sensitive():
    base = cluster_key("fd537409", "goal", "1:36")
    assert base == cluster_key("fd537409", "goal", "1:36")  # stable across calls
    assert cluster_key("fd537369", "goal", "1:36") != base  # match_id matters
    assert cluster_key("fd537409", "penalty", "1:36") != base  # type_group matters
    assert cluster_key("fd537409", "goal", "1:42") != base  # bucket matters


# --- clustering determinism + order-independence (M3 box 2) -------------------


def test_clustering_identical_across_repeated_runs():
    claims = _load("fd537409")
    assert cluster(claims, match_id="fd537409") == cluster(claims, match_id="fd537409")


def test_clustering_order_independent_under_shuffle():
    for match_id in ("fd537409", "fd537369"):
        claims = _load(match_id)
        reference = cluster(claims, match_id=match_id)
        # Deterministic (seeded) shuffles — never unseeded randomness.
        for seed in (1234, 7, 99999):
            shuffled = list(claims)
            random.Random(seed).shuffle(shuffled)
            result = cluster(shuffled, match_id=match_id)
            assert result == reference, f"{match_id} order-dependent at seed {seed}"
            # keys and their order are identical too
            assert [c.cluster_key for c in result] == [c.cluster_key for c in reference]


def test_cluster_keys_are_unique_within_a_match():
    for match_id in ("fd537409", "fd537369"):
        clusters = cluster(_load(match_id), match_id=match_id)
        keys = [c.cluster_key for c in clusters]
        assert len(keys) == len(set(keys))


# --- basic clusters form on the fixture golden claim sets --------------------


def test_basic_clusters_form_fd537409():
    claims = _load("fd537409")
    clusters = cluster(claims, match_id="fd537409")
    assert all(isinstance(c, Cluster) for c in clusters)
    assert all(c.match_id == "fd537409" for c in clusters)

    # Every claim lands in exactly one cluster (partition, no loss/dup).
    assigned = [cid for c in clusters for cid in c.claim_ids]
    assert len(assigned) == len(claims) == 41
    assert set(assigned) == {c.claim_id for c in claims}

    by_group: dict[str, list] = {}
    for c in clusters:
        by_group.setdefault(c.type_group, []).append(c)

    # 5 goal clusters: minutes 36, 42, the first-half-stoppage Musa goal, then 47
    # and 85 in the second half. S12 UPDATE: S11 saw 6 goals because the Musa goal
    # split into 45+0 (tsdb "45'") and 45+5 (four sources "45'+5") — S11's comment
    # flagged "VAR/stoppage reconciliation is deferred to S12". S12's stoppage-time
    # notation reconciliation (core._cluster_minute) collapses both notations to the
    # period-1 boundary, so the one real Musa goal is now ONE cluster (bucket 1:45),
    # dropping the old "1:50" bucket. Documented heuristic change (SPEC §5).
    assert len(by_group["goal"]) == 5
    goal_buckets = sorted(c.minute_bucket for c in by_group["goal"])
    assert goal_buckets == ["1:36", "1:42", "1:45", "2:47", "2:85"]

    # The 36' goal: all five sources' claims land in ONE cluster.
    goal_36 = next(c for c in by_group["goal"] if c.minute_bucket == "1:36")
    assert len(goal_36.claim_ids) == 5

    # The reconciled first-half-stoppage Musa goal: tsdb "45'" + four "45'+5" -> 5.
    goal_45 = next(c for c in by_group["goal"] if c.minute_bucket == "1:45")
    assert len(goal_45.claim_ids) == 5

    # One penalty episode = one cluster: award@9 + missed@10 + scored@12 (x5),
    # each within ±2 of its neighbour, chain into a single penalty cluster.
    assert len(by_group["penalty"]) == 1
    assert len(by_group["penalty"][0].claim_ids) == 7

    # Substitutions split into 5 proximity runs: {58},{66,66},{72,72,72},
    # {78,78,80},{87}.
    assert len(by_group["substitution"]) == 5

    # S12 UPDATE: 12 -> 11 (one fewer goal cluster after stoppage reconciliation).
    assert len(clusters) == 11


def test_basic_clusters_form_fd537369():
    claims = _load("fd537369")
    clusters = cluster(claims, match_id="fd537369")

    assigned = [cid for c in clusters for cid in c.claim_ids]
    assert len(assigned) == len(claims) == 16
    assert set(assigned) == {c.claim_id for c in claims}

    by_group: dict[str, list] = {}
    for c in clusters:
        by_group.setdefault(c.type_group, []).append(c)

    # Two card clusters: both sources' 16' yellow -> one p1 cluster; the 90+3
    # yellow is a separate p2 cluster.
    assert len(by_group["card"]) == 2
    card_16 = next(c for c in by_group["card"] if c.minute_bucket == "1:16")
    assert len(card_16.claim_ids) == 2

    assert len(clusters) == 7
