"""`wdp daily` / `wdp backfill` / `wdp capture-draw` + the Actions workflow.

Deterministic and offline: the shared Fetcher is swapped for a MockTransport one
and the archive store points at tmp_path. Covers:
  - daily spine-only mode (no private archive): refreshes data/spine, skips press,
    runs the M2/M3 no-op stage hooks, does no git.
  - daily full mode (private archive configured): also archives non-spine sources.
  - backfill orders FIFA sources before press (SPEC §4 / brief §12.8 link rot).
  - capture-draw is an honest no-op while rules/draw-2026.yaml has no URLs.
  - the daily.yml workflow parses, crons at 03:00 UTC, and stages ONLY data/spine.
"""

from pathlib import Path

import httpx
import yaml
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter

runner = CliRunner()

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml"

WC_FIXTURES = {
    "matches": [
        {"id": 100, "utcDate": "2026-06-11T16:00:00Z", "status": "FINISHED"},
        {"id": 200, "utcDate": "2026-07-15T19:00:00Z", "status": "FINISHED"},
        {"id": 300, "utcDate": "2026-07-19T19:00:00Z", "status": "SCHEDULED"},  # not played
    ]
}


def _match_json(fd_id: int) -> dict:
    return {"id": fd_id, "utcDate": "2026-07-15T19:00:00Z", "status": "FINISHED"}


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "competitions/WC/matches" in url:
        return httpx.Response(200, json=WC_FIXTURES)
    if "api.football-data.org/v4/matches/" in url:
        fd_id = int(url.rstrip("/").rsplit("/", 1)[-1])
        return httpx.Response(200, json=_match_json(fd_id))
    if url.endswith(".pdf"):
        return httpx.Response(200, content=b"%PDF-1.7\nfake\n%%EOF")
    if "api-sports.io" in url:
        return httpx.Response(200, json={"response": []})
    if "fifa.com" in url:
        return httpx.Response(200, content=b"<html>fifa</html>")
    if "bbc.com" in url:
        return httpx.Response(200, content=b"<html>bbc</html>")
    if "theguardian.com" in url:
        return httpx.Response(200, content=b"<html>guardian</html>")
    if "espn.com" in url:
        return httpx.Response(200, json={"commentary": [], "keyEvents": []})
    if "wikipedia.org" in url:
        return httpx.Response(200, content=b"<html>wiki</html>")
    if "thesportsdb.com" in url:
        return httpx.Response(200, json={"timeline": None})
    return httpx.Response(404, content=b"unexpected")


def _fetcher() -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(_handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def _setup(monkeypatch, tmp_path, *, private: bool):
    spine_dir = tmp_path / "spine"
    spine_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(cli, "SPINE_DIR", spine_dir)
    monkeypatch.setattr(cli, "_build_fetcher", _fetcher)
    monkeypatch.setenv("FOOTBALL_DATA_TOKEN", "token")
    monkeypatch.setenv("API_FOOTBALL_KEY", "key")
    monkeypatch.delenv("WDP_TSDB_KEY", raising=False)
    if private:
        monkeypatch.setenv("WDP_RAW_ARCHIVE_PATH", str(tmp_path / "archive"))
    else:
        monkeypatch.delenv("WDP_RAW_ARCHIVE_PATH", raising=False)
    return spine_dir


# --- daily -------------------------------------------------------------------


def test_daily_spine_only_refreshes_spine_and_runs_noop_stages(tmp_path, monkeypatch):
    spine_dir = _setup(monkeypatch, tmp_path, private=False)

    result = runner.invoke(cli.app, ["daily"])
    assert result.exit_code == 0, result.output

    # played matches only (100, 200); the SCHEDULED match 300 is excluded
    assert "2/3 WC matches" in result.output
    assert "spine-only" in result.output
    assert "spine fd100 -> data/spine/fd100.json" in result.output
    assert "spine fd200 -> data/spine/fd200.json" in result.output
    assert "fd300" not in result.output

    # spine files were actually written into the committed data/spine location
    assert (spine_dir / "fd100.json").is_file()
    assert (spine_dir / "fd200.json").is_file()

    # no press sources touched in spine-only mode
    assert "archive match" not in result.output
    for later_stage in ("parse stage", "snapshot stage", "cluster stage"):
        assert later_stage in result.output
    # spine-only mode has no private raw -> nothing parses -> nothing clusters
    assert "daily cluster stage done: 0 match(es) clustered + scored (shadow)" in result.output
    assert "commit stage: handled by the Actions workflow" in result.output


def test_daily_full_mode_also_archives_non_spine_sources(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=True)

    result = runner.invoke(cli.app, ["daily"])
    assert result.exit_code == 0, result.output

    assert "full (private archive)" in result.output
    # spine refreshed AND the non-spine per-match archive ran
    assert "spine fd200 -> data/spine/fd200.json" in result.output
    assert "archive match fd200" in result.output
    for sid in ("bbc", "guardian", "espn", "wikipedia", "fifa_web", "apifootball", "tsdb"):
        assert sid in result.output
    # fdorg is refreshed via the spine writer, not re-run as a per-match handler row
    assert "fdorg" not in result.output


def test_daily_since_overrides_played_filter(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=False)

    result = runner.invoke(cli.app, ["daily", "--since", "2026-07-01"])
    assert result.exit_code == 0, result.output
    # since-filter keeps 200 (kept) + 300 (after date, played-status ignored),
    # drops 100 (before date)
    assert "2/3 WC matches" in result.output
    assert "fd200" in result.output
    assert "fd300" in result.output
    assert "fd100" not in result.output


# --- backfill ----------------------------------------------------------------


def test_backfill_orders_fifa_first(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=True)

    result = runner.invoke(cli.app, ["backfill"])
    assert result.exit_code == 0, result.output
    out = result.output

    # only played matches enter the backfill (100, 200); 300 is SCHEDULED
    assert "2 played WC 2026 matches" in out
    # FIFA pass precedes press precedes supplement (SPEC §4 / brief §12.8)
    fifa = out.index("backfill pass: fifa")
    press = out.index("backfill pass: press")
    supplement = out.index("backfill pass: supplement")
    assert fifa < press < supplement
    # FIFA sources are actually hit before the press sources appear
    assert out.index("fifa_web") < out.index("bbc")
    # a live-capture pass over the most-recent matches closes it out
    assert "backfill live-capture pass" in out


def test_backfill_requires_private_archive(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=False)  # no WDP_RAW_ARCHIVE_PATH
    result = runner.invoke(cli.app, ["backfill"])
    assert result.exit_code != 0


# --- capture-draw ------------------------------------------------------------


def test_capture_draw_is_honest_noop_without_urls(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=True)
    result = runner.invoke(cli.app, ["capture-draw"])
    assert result.exit_code == 0, result.output
    assert "no confirmed draw-procedure URLs" in result.output


def test_capture_draw_archives_configured_pages(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, private=True)
    draw_file = tmp_path / "draw-2026.yaml"
    draw_file.write_text(
        yaml.safe_dump(
            {
                "capture": {
                    "archive_match_id": "draw-2026",
                    "source_id": "fifa_draw",
                    "pages": ["https://www.fifa.com/en/draw"],
                }
            }
        )
    )
    monkeypatch.setattr(cli, "DRAW_RULES_FILE", draw_file)

    result = runner.invoke(cli.app, ["capture-draw"])
    assert result.exit_code == 0, result.output
    assert "archiving 1 draw-procedure page" in result.output
    assert "written" in result.output
    archived = list((tmp_path / "archive" / "draw-2026").rglob("*.html"))
    assert len(archived) == 1


# --- workflow YAML -----------------------------------------------------------


def test_daily_workflow_yaml_is_valid_and_crons_at_03_utc():
    wf = yaml.safe_load(WORKFLOW.read_text())
    assert wf is not None
    # PyYAML parses the bare `on:` key as boolean True (YAML 1.1); accept either.
    triggers = wf.get("on", wf.get(True))
    crons = [entry["cron"] for entry in triggers["schedule"]]
    assert "0 3 * * *" in crons
    assert "workflow_dispatch" in triggers


def test_daily_workflow_commit_scope_is_derived_data_only():
    """SPEC §9: the bot commit stages ONLY derived data/ (spine + claims + clusters
    + score), never decisions/aliases/rules."""
    wf = yaml.safe_load(WORKFLOW.read_text())
    steps = wf["jobs"]["archive"]["steps"]
    commit = next(s for s in steps if "add data/spine" in s.get("run", ""))
    script = commit["run"]
    expected = "git add data/spine data/claims data/clusters data/score"
    assert expected in script
    # the commit script itself stages nothing but the derived data/ outputs
    assert "data/decisions" not in script
    assert "data/aliases" not in script
    assert "git add rules" not in script
    for git_add in [ln.strip() for ln in script.splitlines() if "git add" in ln]:
        assert git_add == expected, git_add


def test_daily_workflow_env_is_only_the_two_data_tokens():
    """SPEC §9: Actions receives only FOOTBALL_DATA_TOKEN + API_FOOTBALL_KEY."""
    wf = yaml.safe_load(WORKFLOW.read_text())
    env = wf["jobs"]["archive"]["env"]
    assert set(env) == {"FOOTBALL_DATA_TOKEN", "API_FOOTBALL_KEY"}
    # no LLM keys leak into CI
    text = WORKFLOW.read_text()
    assert "ANTHROPIC_API_KEY" not in text
    assert "OPENAI_API_KEY" not in text
