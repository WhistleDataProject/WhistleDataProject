"""`wdp resolve` CLI: discovers press ids into spine.source_ids, then archive fetches.

Deterministic, offline: the shared Fetcher is swapped for a MockTransport one and
SPINE_DIR points at tmp_path. Covers the acceptance path — resolve populates
source_ids for espn + tsdb + wikipedia with NO hand-curated ids, and a subsequent
`wdp archive` stops skipping those sources ("no <id> in spine source_ids").
"""

import json

import httpx
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter

runner = CliRunner()

MATCH_ID = "fd537409"
SPINE = {
    "match_id": MATCH_ID,
    "fd_match_id": 537409,
    "utc_date": "2026-06-17T19:00:00Z",
    "stage": "GROUP_STAGE",
    "group": "GROUP_L",
    "home_team": {"name": "England", "short_name": "England", "tla": "ENG"},
    "away_team": {"name": "Croatia", "short_name": "Croatia", "tla": "CRO"},
}

ESPN = {
    "events": [
        {
            "id": "760437",
            "competitions": [
                {
                    "competitors": [
                        {"team": {"displayName": "England"}},
                        {"team": {"displayName": "Croatia"}},
                    ]
                }
            ],
        }
    ]
}
TSDB = {"events": [{"idEvent": "2391743", "strHomeTeam": "England", "strAwayTeam": "Croatia"}]}


def _resolve_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "scoreboard" in url:
        return httpx.Response(200, json=ESPN)
    if "eventsday" in url:
        return httpx.Response(200, json=TSDB)
    if "rest_v1/page/summary" in url:
        return httpx.Response(200, json={"title": "2026 FIFA World Cup Group L"})
    return httpx.Response(404, content=b"unexpected")


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def _setup(monkeypatch, tmp_path, handler, spine):
    spine_dir = tmp_path / "spine"
    spine_dir.mkdir(parents=True, exist_ok=True)
    (spine_dir / f"{MATCH_ID}.json").write_text(json.dumps(spine, indent=2) + "\n")
    monkeypatch.setattr(cli, "SPINE_DIR", spine_dir)
    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(handler))
    monkeypatch.setenv("WDP_RAW_ARCHIVE_PATH", str(tmp_path / "archive"))
    monkeypatch.setenv("FOOTBALL_DATA_TOKEN", "token")
    monkeypatch.setenv("API_FOOTBALL_KEY", "key")
    monkeypatch.delenv("WDP_TSDB_KEY", raising=False)
    monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)
    return spine_dir


def test_resolve_populates_source_ids_with_no_hand_curated_ids(tmp_path, monkeypatch):
    spine_dir = _setup(monkeypatch, tmp_path, _resolve_handler, SPINE)

    result = runner.invoke(cli.app, ["resolve", "--match", MATCH_ID])
    assert result.exit_code == 0, result.output
    assert "resolved espn_event_id=760437" in result.output
    assert "resolved tsdb_event_id=2391743" in result.output
    assert "resolved page_title=2026_FIFA_World_Cup_Group_L" in result.output
    # guardian with no key is an honest gap, not a fabricated id or a crash
    assert "guardian" in result.output and "GUARDIAN_API_KEY" in result.output

    written = json.loads((spine_dir / f"{MATCH_ID}.json").read_text())["source_ids"]
    assert written == {
        "espn_event_id": "760437",
        "tsdb_event_id": "2391743",
        "page_title": "2026_FIFA_World_Cup_Group_L",
    }


def test_resolved_spine_lets_archive_fetch_those_press_sources(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, _resolve_handler, SPINE)
    resolve_res = runner.invoke(cli.app, ["resolve", "--match", MATCH_ID])
    assert resolve_res.exit_code == 0, resolve_res.output

    # archive now sees the resolved ids -> no "no <id> in spine source_ids" skips
    def archive_handler(request):
        url = str(request.url)
        if "api.football-data.org" in url:
            return httpx.Response(200, json={"id": 537409, "status": "FINISHED"})
        if "espn.com" in url:
            return httpx.Response(200, json={"commentary": [], "keyEvents": []})
        if "wikipedia.org" in url:
            return httpx.Response(200, content=b"<html>report</html>")
        if "thesportsdb.com" in url:
            return httpx.Response(200, json={"timeline": None})
        return httpx.Response(200, content=b"stub")

    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(archive_handler))
    archive_res = runner.invoke(cli.app, ["archive", "--match", MATCH_ID])
    assert archive_res.exit_code == 0, archive_res.output
    for sid in ("espn", "wikipedia", "tsdb"):
        assert f"no {sid}" not in archive_res.output  # not skipped for a missing id
    assert "no espn_event_id in spine source_ids" not in archive_res.output
    assert "no page_title in spine source_ids" not in archive_res.output
    assert "no tsdb_event_id in spine source_ids" not in archive_res.output


def test_resolve_requires_exactly_one_selector(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, _resolve_handler, SPINE)
    both = runner.invoke(cli.app, ["resolve", "--match", MATCH_ID, "--since", "2026-06-01"])
    assert both.exit_code == 2
    neither = runner.invoke(cli.app, ["resolve"])
    assert neither.exit_code == 2


def test_resolve_since_iterates_committed_spines(tmp_path, monkeypatch):
    spine_dir = _setup(monkeypatch, tmp_path, _resolve_handler, SPINE)
    # a second, older spine that the --since filter must exclude
    old = {**SPINE, "match_id": "fd500000", "utc_date": "2026-01-01T00:00:00Z"}
    (spine_dir / "fd500000.json").write_text(json.dumps(old))

    result = runner.invoke(cli.app, ["resolve", "--since", "2026-06-01"])
    assert result.exit_code == 0, result.output
    assert "1 committed spine(s)" in result.output
    assert "resolve fd537409" in result.output
    assert "fd500000" not in result.output
