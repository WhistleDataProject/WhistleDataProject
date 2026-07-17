"""Edge heuristics + golden clusters (SPEC §5, T3.2-T3.3).

Covers the three S12 named edge cases — stoppage-time notation, VAR write-up lag,
and entity-conflict splitting — plus loaded-equality of the clusterer against the
committed golden ``clusters.yaml`` for both real fixtures.

HONESTY: the golden ``fixtures/<match>/golden/clusters.yaml`` files are
AGENT-GENERATED and PROVISIONAL — they record the deterministic clusterer output
and are pending Thomas's hand-verification (this issue is ``human``-labeled). The
inline claim lists in the named-case tests are SYNTHETIC hand-built fixtures
(clearly commented as such); they are NOT written into the real-match goldens.
"""

import random
from pathlib import Path

import yaml

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, read_claims_jsonl
from wdp.cluster import cluster

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


# --- helpers -----------------------------------------------------------------


def _load(match_id: str):
    return read_claims_jsonl(FIXTURES / match_id / "golden" / "claims.jsonl")


def _cluster_to_dict(c) -> dict:
    """Same shape the golden clusters.yaml records (see the generator/goldens)."""
    return {
        "cluster_key": c.cluster_key,
        "match_id": c.match_id,
        "type_group": c.type_group,
        "period": c.period,
        "minute_bucket": c.minute_bucket,
        "anchor_minute": c.anchor_minute,
        "claim_ids": list(c.claim_ids),
    }


def _synthetic_claim(
    *,
    source_id: str,
    match_id: str,
    minute_raw: str,
    incident_type: IncidentType,
    raw_text: str,
    entities: dict | None = None,
    period: int | None = None,
) -> Claim:
    """Build one SYNTHETIC claim (hand-built edge fixture, not a real match claim)."""
    return Claim(
        claim_id=make_claim_id(source_id, match_id, minute_raw, incident_type, raw_text),
        source_id=source_id,
        url=f"https://example.test/{source_id}",
        retrieved_at="2026-07-17T00:00:00Z",
        match_id=match_id,
        minute=Minute.parse(minute_raw, period=period),
        incident_type=incident_type,
        description=raw_text,
        raw_text=raw_text,
        entities=entities,
    )


# --- golden clusters.yaml (SPEC §5 acceptance) -------------------------------


def test_golden_clusters_match_generated_output():
    """Clusterer output == committed golden clusters.yaml, for both real fixtures.

    Golden files are AGENT-GENERATED / PROVISIONAL pending Thomas's verification.
    """
    for match_id in ("fd537409", "fd537369"):
        golden = yaml.safe_load(
            (FIXTURES / match_id / "golden" / "clusters.yaml").read_text(encoding="utf-8")
        )
        produced = [_cluster_to_dict(c) for c in cluster(_load(match_id), match_id=match_id)]
        assert produced == golden, f"{match_id} clusters diverged from golden"


def test_golden_clusters_stable_under_shuffle():
    """Golden equality holds regardless of input claim order (determinism, SPEC §5)."""
    for match_id in ("fd537409", "fd537369"):
        golden = yaml.safe_load(
            (FIXTURES / match_id / "golden" / "clusters.yaml").read_text(encoding="utf-8")
        )
        claims = _load(match_id)
        for seed in (1, 42, 2026):
            shuffled = list(claims)
            random.Random(seed).shuffle(shuffled)
            produced = [_cluster_to_dict(c) for c in cluster(shuffled, match_id=match_id)]
            assert produced == golden, f"{match_id} order-dependent at seed {seed}"


# --- named edge case 1: stoppage-time notation (45+2 vs 47') ------------------


def test_stoppage_45plus2_vs_47():
    """`45+2` (period-1 stoppage, eff 47) and `47'` (period-2, eff 47) must NOT
    merge despite the same effective minute — different periods are different
    partitions. And two notations of the SAME first-half-stoppage goal (`45'` vs
    `45'+5`) MUST reconcile into one cluster. SYNTHETIC hand-built claims."""
    mid = "synthetic_stoppage"
    # Same effective minute (47) but genuinely different moments.
    first_half_stoppage = _synthetic_claim(
        source_id="a", match_id=mid, minute_raw="45+2",
        incident_type=IncidentType.GOAL, raw_text="First-half stoppage goal 45+2",
    )
    second_half = _synthetic_claim(
        source_id="b", match_id=mid, minute_raw="47'",
        incident_type=IncidentType.GOAL, raw_text="Second-half goal 47",
    )
    assert first_half_stoppage.minute.period == 1
    assert second_half.minute.period == 2

    clusters = cluster([first_half_stoppage, second_half], match_id=mid)
    assert len(clusters) == 2  # NOT merged: period-aware
    assert {c.minute_bucket for c in clusters} == {"1:47", "2:47"}

    # Two sources notating the ONE Musa-style first-half-stoppage goal.
    bare = _synthetic_claim(
        source_id="tsdb", match_id=mid, minute_raw="45'",
        incident_type=IncidentType.GOAL, raw_text="Normal Goal 45",
    )
    plus_five = _synthetic_claim(
        source_id="bbc", match_id=mid, minute_raw="45'+5",
        incident_type=IncidentType.GOAL, raw_text="Goal 45+5",
    )
    reconciled = cluster([bare, plus_five], match_id=mid)
    assert len(reconciled) == 1  # stoppage notation reconciled
    assert reconciled[0].minute_bucket == "1:45"
    assert len(reconciled[0].claim_ids) == 2


# --- named edge case 2: VAR write-up lag (overturn joins check) ---------------


def test_var_overturn_joins_check():
    """A `var_overturn` written up 4 min after its `var_check` joins the one VAR
    episode (±4 tolerance), while a non-VAR pair 4 min apart (±2) stays split.
    SYNTHETIC hand-built claims."""
    mid = "synthetic_var"
    check = _synthetic_claim(
        source_id="a", match_id=mid, minute_raw="50'",
        incident_type=IncidentType.VAR_CHECK_PENALTY, raw_text="VAR check penalty 50",
    )
    overturn = _synthetic_claim(
        source_id="b", match_id=mid, minute_raw="54'",
        incident_type=IncidentType.VAR_OVERTURN_PENALTY_AWARDED,
        raw_text="VAR overturn penalty awarded 54",
    )
    var_clusters = cluster([check, overturn], match_id=mid)
    assert len(var_clusters) == 1  # 4-min write-up lag bridged
    assert var_clusters[0].type_group == "var"
    assert len(var_clusters[0].claim_ids) == 2

    # Control: two goals 4 min apart (±2) do NOT join.
    g1 = _synthetic_claim(
        source_id="a", match_id=mid, minute_raw="50'",
        incident_type=IncidentType.GOAL, raw_text="Goal 50",
    )
    g2 = _synthetic_claim(
        source_id="b", match_id=mid, minute_raw="54'",
        incident_type=IncidentType.GOAL, raw_text="Goal 54",
    )
    goal_clusters = cluster([g1, g2], match_id=mid)
    assert len(goal_clusters) == 2  # non-VAR keeps ±2, 4 > 2 -> split


# --- named edge case 3: entity-conflict splitting -----------------------------


def test_entity_conflict_splits():
    """Two co-located claims resolved to DIFFERENT entities split into two
    clusters (with distinct keys); a signature-less (entities=None) claim does NOT
    force a split. SYNTHETIC hand-built claims."""
    mid = "synthetic_entity"
    # Same minute + type_group, but resolved to two different players.
    card_a = _synthetic_claim(
        source_id="a", match_id=mid, minute_raw="70'",
        incident_type=IncidentType.CARD_YELLOW, raw_text="Yellow card player A 70",
        entities={"player": "Player A", "team": "X"},
    )
    card_b = _synthetic_claim(
        source_id="b", match_id=mid, minute_raw="70'",
        incident_type=IncidentType.CARD_YELLOW, raw_text="Yellow card player B 70",
        entities={"player": "Player B", "team": "Y"},
    )
    split = cluster([card_a, card_b], match_id=mid)
    assert len(split) == 2  # conflicting entities split the cluster
    assert len({c.cluster_key for c in split}) == 2  # keys stay unique after split
    # Each split cluster holds exactly one member.
    assert sorted(len(c.claim_ids) for c in split) == [1, 1]

    # A None-entity claim does NOT force a split: A + None (one non-empty sig) -> 1.
    card_none = _synthetic_claim(
        source_id="c", match_id=mid, minute_raw="70'",
        incident_type=IncidentType.CARD_YELLOW, raw_text="Yellow card unresolved 70",
        entities=None,
    )
    no_split = cluster([card_a, card_none], match_id=mid)
    assert len(no_split) == 1  # None doesn't force a split
    assert len(no_split[0].claim_ids) == 2
    # Non-split cluster keeps the plain (unsuffixed) bucket ("70'" -> period 2).
    assert no_split[0].minute_bucket == "2:70"
