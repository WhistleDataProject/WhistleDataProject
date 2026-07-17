"""Review UI part 2 — draft editor + decisions YAML (SPEC §3.5, §7, M4 box 3).

Acceptance (S16):
- full approve/reject/dispute loop on a fixture writes valid decisions YAML;
- decisions YAML round-trips.

Offline (SPEC §10): the Starlette TestClient drives the ASGI app in-process; the
fixture fd537409 supplies clusters via the minimal DuckDB loader (PLAN A6);
decisions are written under a tmp dir (``decisions_dir`` seam).
"""

from __future__ import annotations

import yaml
from fastapi.testclient import TestClient

from wdp.review import create_app
from wdp.review.data import load_review_match
from wdp.review.decisions import (
    Decision,
    DecisionMinute,
    DecisionOverrides,
    DecisionParticipant,
    decisions_path,
    decisions_to_yaml,
    read_decisions,
    save_decision,
    write_decisions,
)

FIXTURE = "fd537409"


def _keys():
    review = load_review_match(FIXTURE)
    return review, [c.cluster_key for c in review.clusters]


# --- decisions model + store round-trip --------------------------------------


def test_decisions_round_trip(tmp_path):
    decisions = [
        Decision(
            cluster_key="bbb",
            action="approve",
            incident_seq=1,
            overrides=DecisionOverrides(
                type="var_overturn_penalty_awarded",
                minute=DecisionMinute(period=2, minute=63, added=0),
                participants=[
                    DecisionParticipant(
                        role="won_by", player_name="A. Player", team_name="England"
                    )
                ],
            ),
            citation_roles={"clm_x": "primary", "clm_y": "secondary"},
            note="clear overturn",
        ),
        Decision(cluster_key="aaa", action="reject", note="not an incident"),
    ]
    write_decisions(decisions, FIXTURE, tmp_path)
    reread = read_decisions(FIXTURE, tmp_path)
    # Written cluster_key-ordered; content preserved exactly.
    assert [d.cluster_key for d in reread] == ["aaa", "bbb"]
    by_key = {d.cluster_key: d for d in reread}
    assert by_key["bbb"] == decisions[0]
    assert by_key["aaa"].action == "reject"
    assert by_key["aaa"].incident_seq is None
    # Serialization is stable (byte-identical on re-dump).
    assert decisions_to_yaml(reread) == decisions_to_yaml(decisions)


def test_saved_yaml_matches_spec_shape(tmp_path):
    save_decision(
        Decision(
            cluster_key="k1",
            action="approve",
            overrides=DecisionOverrides(
                minute=DecisionMinute(period=1, minute=36)
            ),
            citation_roles={"clm_a": "primary"},
        ),
        FIXTURE,
        tmp_path,
    )
    raw = yaml.safe_load(decisions_path(FIXTURE, tmp_path).read_text())
    assert raw[0]["cluster_key"] == "k1"
    assert raw[0]["action"] == "approve"
    assert raw[0]["incident_seq"] == 1  # auto-assigned
    assert raw[0]["overrides"]["minute"] == {"period": 1, "minute": 36, "added": 0}
    assert raw[0]["citation_roles"] == {"clm_a": "primary"}


def test_incident_seq_autoincrements_for_approvals(tmp_path):
    save_decision(Decision(cluster_key="k1", action="approve"), FIXTURE, tmp_path)
    save_decision(Decision(cluster_key="k2", action="approve"), FIXTURE, tmp_path)
    save_decision(Decision(cluster_key="k3", action="reject"), FIXTURE, tmp_path)
    seqs = {d.cluster_key: d.incident_seq for d in read_decisions(FIXTURE, tmp_path)}
    assert seqs["k1"] == 1
    assert seqs["k2"] == 2
    assert seqs["k3"] is None


def test_save_decision_upserts_by_cluster_key(tmp_path):
    save_decision(Decision(cluster_key="k1", action="approve"), FIXTURE, tmp_path)
    save_decision(
        Decision(cluster_key="k1", action="dispute", note="second thoughts"),
        FIXTURE,
        tmp_path,
    )
    stored = read_decisions(FIXTURE, tmp_path)
    assert len(stored) == 1  # replaced, not appended
    assert stored[0].action == "dispute"
    assert stored[0].note == "second thoughts"


# --- full approve/reject/dispute loop through the app ------------------------


def app_and_client(tmp_path):
    app = create_app(FIXTURE, decisions_dir=tmp_path)
    return TestClient(app)


def test_editor_renders_for_a_cluster(tmp_path):
    _, keys = _keys()
    client = app_and_client(tmp_path)
    resp = client.get(f"/cluster/{keys[0]}/editor")
    assert resp.status_code == 200
    assert 'name="type"' in resp.text
    assert 'name="action" value="approve"' in resp.text
    assert 'name="period"' in resp.text


def test_editor_unknown_cluster_404(tmp_path):
    client = app_and_client(tmp_path)
    assert client.get("/cluster/deadbeef/editor").status_code == 404


def test_approve_writes_valid_decisions_yaml(tmp_path):
    _, keys = _keys()
    key = keys[0]
    client = app_and_client(tmp_path)
    resp = client.post(
        f"/cluster/{key}/decide",
        data={
            "action": "approve",
            "type": "goal",
            "period": "1",
            "minute": "36",
            "added": "0",
            "p_role_0": "scorer",
            "p_player_0": "H. Kane",
            "p_team_0": "England",
            "note": "clean goal",
        },
    )
    assert resp.status_code == 200
    assert "approve" in resp.text  # decidezone badge

    stored = read_decisions(FIXTURE, tmp_path)
    assert len(stored) == 1
    d = stored[0]
    assert d.cluster_key == key
    assert d.action == "approve"
    assert d.incident_seq == 1
    assert d.overrides.type == "goal"
    assert d.overrides.minute == DecisionMinute(period=1, minute=36, added=0)
    assert d.overrides.participants[0].player_name == "H. Kane"
    assert d.note == "clean goal"


def test_full_approve_reject_dispute_loop(tmp_path):
    _, keys = _keys()
    assert len(keys) >= 3, "fixture should have >=3 clusters for the loop"
    client = app_and_client(tmp_path)

    client.post(keys_url(keys[0]), data={"action": "approve", "type": "goal",
                                         "period": "1", "minute": "36"})
    client.post(keys_url(keys[1]), data={"action": "reject", "note": "noise"})
    client.post(keys_url(keys[2]), data={"action": "dispute", "note": "unclear"})

    stored = {d.cluster_key: d for d in read_decisions(FIXTURE, tmp_path)}
    assert stored[keys[0]].action == "approve" and stored[keys[0]].incident_seq == 1
    assert stored[keys[1]].action == "reject" and stored[keys[1]].incident_seq is None
    assert stored[keys[2]].action == "dispute" and stored[keys[2]].incident_seq is None

    # The written file is valid YAML and re-round-trips unchanged.
    reread = read_decisions(FIXTURE, tmp_path)
    assert decisions_to_yaml(reread) == decisions_to_yaml(list(stored.values()))


def test_decide_bad_action_400(tmp_path):
    _, keys = _keys()
    client = app_and_client(tmp_path)
    resp = client.post(keys_url(keys[0]), data={"action": "maybe"})
    assert resp.status_code == 400


def test_queue_shows_decision_after_deciding(tmp_path):
    _, keys = _keys()
    client = app_and_client(tmp_path)
    client.post(keys_url(keys[0]), data={"action": "approve", "type": "goal",
                                         "period": "1", "minute": "36"})
    html = client.get("/").text
    assert "Re-decide" in html  # the decided cluster now offers re-decide
    assert "decided-approve" in html


def keys_url(cluster_key: str) -> str:
    return f"/cluster/{cluster_key}/decide"
