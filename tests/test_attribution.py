"""Layer 2 attribution engine + deterministic rebuild (M5 T5.1-T5.2, box 2).

Acceptance (PLAN S19 / MILESTONES M5 box 2):
- the ``attributions`` table carries ``ruleset_version`` on every derived row;
- changing an attribution rule and rebuilding changes ONLY the derived table —
  every Layer 1 fact table (matches, claims, incidents, participants, citations,
  clusters, scores, ...) is byte-for-byte identical;
- the rebuild is deterministic: same inputs + same rules twice ⇒ identical tables.

HONESTY: built against the AGENT-GENERATED, PROVISIONAL golden incidents
(``fixtures/<match>/golden/incidents.yaml``), same status as the golden clusters.
Offline (SPEC §10): everything is assembled from committed fixtures + rules, no
network, no extraction providers.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from wdp.build import (
    DERIVED_TABLES,
    TABLES,
    all_snapshots,
    build_db,
    derive_attributions,
    load_attribution_rules,
    open_db,
)
from wdp.build.attribution import AttributionRules, MatchTeams
from wdp.canon.core import read_incidents_yaml
from wdp.entities import EntityResolver

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
DATA = ROOT / "data"
GOLDEN_MATCHES = ["fd537409", "fd537369"]


# --- fixtures ----------------------------------------------------------------


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    """A minimal committed-style data/ root assembled from the golden fixtures.

    spine (from the committed data/spine) + immutable claims + canonical incidents
    for the two golden matches — enough to populate matches, claims, incidents,
    participants, citations, and the derived attributions.
    """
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


def _default_rules() -> AttributionRules:
    return load_attribution_rules(ROOT / "rules" / "attribution.yaml")


def _favours_only(rules: AttributionRules) -> AttributionRules:
    """A modified ruleset: bumped version, AGAINST directives dropped everywhere.

    Guaranteed to change the derived rows (the golden incidents produce AGAINST
    rows) without touching any Layer 1 input.
    """
    return AttributionRules(
        ruleset_version="9999.0.0-test",
        rules={
            itype: [d for d in directives if d.direction == "FAVOURS"]
            for itype, directives in rules.rules.items()
        },
    )


def _build(data_root: Path, rules: AttributionRules):
    con = open_db(":memory:")
    build_db(con, data_root=data_root, resolver=EntityResolver.load(), attribution_rules=rules)
    return con


# --- engine unit -------------------------------------------------------------


def test_ruleset_version_stamped_on_every_row():
    """Every derived attribution carries the ruleset_version that produced it."""
    rules = _default_rules()
    incidents = read_incidents_yaml(FIXTURES / "fd537409" / "golden" / "incidents.yaml")
    resolver = EntityResolver.load()
    from wdp.build.loader import match_teams_from_spine
    import json

    spine = json.loads((DATA / "spine" / "fd537409.json").read_text())
    mt = {spine["match_id"]: match_teams_from_spine(spine, resolver)}

    rows = derive_attributions(incidents, match_teams=mt, rules=rules)
    assert rows, "golden incidents should produce attributions"
    assert all(r.ruleset_version == rules.ruleset_version for r in rows)
    assert all(r.direction in ("FAVOURS", "AGAINST") for r in rows)


def test_opponent_resolution_and_neutral_types():
    """FAVOURS/AGAINST land on opposite teams; unlisted types are neutral (no rows)."""
    rules = _default_rules()
    mt = {
        "fd537409": MatchTeams(
            match_id="fd537409",
            labels=("t2", "Croatia"),
            identities={"t2": "t2", "ENG": "t2", "Croatia": "Croatia", "CRO": "Croatia"},
        )
    }
    goal = read_incidents_yaml(FIXTURES / "fd537409" / "golden" / "incidents.yaml")
    # inc_002 is a goal for "Croatia" (decision_subject) — FAVOURS Croatia, AGAINST t2.
    croatia_goal = [i for i in goal if i.incident_id == "inc_fd537409_002"]
    rows = derive_attributions(croatia_goal, match_teams=mt, rules=rules)
    favours = {r.team for r in rows if r.direction == "FAVOURS"}
    against = {r.team for r in rows if r.direction == "AGAINST"}
    assert favours == {"Croatia"}
    assert against == {"t2"}


def test_derivation_is_order_independent_and_deterministic():
    """Same incidents + rules ⇒ identical rows, regardless of input order."""
    rules = _default_rules()
    incidents = read_incidents_yaml(FIXTURES / "fd537409" / "golden" / "incidents.yaml")
    resolver = EntityResolver.load()
    from wdp.build.loader import match_teams_from_spine
    import json

    spine = json.loads((DATA / "spine" / "fd537409.json").read_text())
    mt = {spine["match_id"]: match_teams_from_spine(spine, resolver)}

    a = derive_attributions(incidents, match_teams=mt, rules=rules)
    b = derive_attributions(list(reversed(incidents)), match_teams=mt, rules=rules)
    assert [r.model_dump() for r in a] == [r.model_dump() for r in b]


# --- full rebuild: determinism + the partition property ----------------------


def test_full_rebuild_is_deterministic(data_root: Path):
    """Same inputs + same rules, rebuilt twice ⇒ every table identical (SPEC §10)."""
    rules = _default_rules()
    snap_a = all_snapshots(_build(data_root, rules))
    snap_b = all_snapshots(_build(data_root, rules))
    assert snap_a == snap_b


def test_rule_change_moves_only_the_derived_table(data_root: Path):
    """M5 box 2: change a rule ⇒ ONLY ``attributions`` differs; Layer 1 unchanged."""
    v1 = _default_rules()
    v2 = _favours_only(v1)

    snap1 = all_snapshots(_build(data_root, v1))
    snap2 = all_snapshots(_build(data_root, v2))

    layer1 = [t for t in TABLES if t not in DERIVED_TABLES]
    for t in layer1:
        assert snap1[t] == snap2[t], f"Layer 1 table {t!r} changed on a rule edit"

    # the derived table must actually have moved (the edit had an effect)...
    assert snap1["attributions"] != snap2["attributions"]
    # ...and every row carries its ruleset's stamped version.
    v1_versions = {r[-1] for r in snap1["attributions"]}
    v2_versions = {r[-1] for r in snap2["attributions"]}
    assert v1_versions == {v1.ruleset_version}
    assert v2_versions == {v2.ruleset_version}


def test_attributions_reference_only_real_incidents(data_root: Path):
    """Every attribution's incident_id is a real canonical incident (no orphans)."""
    con = _build(data_root, _default_rules())
    orphans = con.execute(
        "SELECT a.incident_id FROM attributions a "
        "LEFT JOIN incidents i USING (incident_id) WHERE i.incident_id IS NULL"
    ).fetchall()
    assert orphans == []
