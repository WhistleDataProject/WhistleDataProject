"""`wdp archive` CLI: fetches every configured source, idempotent on re-run.

Deterministic, offline: the shared Fetcher is swapped for a MockTransport one and
the archive store points at tmp_path. No real network. Covers --match (every
source hit + idempotent second run + fifa PDF sha256) and --since (WC universe
built from fdorg fixtures, filtered by date).
"""

import json

import httpx
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter

runner = CliRunner()

MATCH_ID = "fd537388"
FIFA_HTML = b'<html><body><a href="/r/match-report.pdf">report</a></body></html>'
PDF_BYTES = b"%PDF-1.7\nfake\n%%EOF"
MATCH_JSON = {"id": 537388, "utcDate": "2026-07-15T19:00:00Z", "status": "FINISHED"}

SOURCE_IDS = {
    "af_fixture_id": 12345,
    "fifa_match_id": "400200123",
    "bbc_live_id": "c0qykky8x8wt",
    "guardian_path": "2026/jul/15/england-v-argentina-world-cup-2026-semi-final-live",
    "espn_event_id": "760515",
    "page_title": "2026_FIFA_World_Cup_final",
    "tsdb_event_id": "2052704",
}

HANDLER_SOURCES = ["fdorg", "apifootball", "fifa_web", "bbc", "guardian", "espn", "wikipedia", "tsdb"]


def _match_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.endswith(".pdf"):
        return httpx.Response(200, content=PDF_BYTES)
    if "api.football-data.org" in url:
        return httpx.Response(200, json=MATCH_JSON)
    if "api-sports.io" in url:
        return httpx.Response(200, json={"response": []})
    if "fifa.com" in url:
        return httpx.Response(200, content=FIFA_HTML)
    if "bbc.com" in url:
        return httpx.Response(200, content=b"<html>bbc live text</html>")
    if "theguardian.com" in url:
        return httpx.Response(200, content=b"<html>guardian mbm</html>")
    if "espn.com" in url:
        return httpx.Response(200, json={"commentary": [], "keyEvents": []})
    if "wikipedia.org" in url:
        return httpx.Response(200, content=b"<html>wiki match report</html>")
    if "thesportsdb.com" in url:
        return httpx.Response(200, json={"timeline": None})
    return httpx.Response(404, content=b"unexpected")


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def _setup(monkeypatch, tmp_path, handler, spine=None):
    archive_dir = tmp_path / "archive"
    spine_dir = tmp_path / "spine"
    spine_dir.mkdir(parents=True, exist_ok=True)
    if spine is not None:
        (spine_dir / f"{MATCH_ID}.json").write_text(json.dumps(spine))
    monkeypatch.setattr(cli, "SPINE_DIR", spine_dir)
    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(handler))
    monkeypatch.setenv("WDP_RAW_ARCHIVE_PATH", str(archive_dir))
    monkeypatch.setenv("FOOTBALL_DATA_TOKEN", "token")
    monkeypatch.setenv("API_FOOTBALL_KEY", "key")
    monkeypatch.delenv("WDP_TSDB_KEY", raising=False)
    return archive_dir


def test_archive_match_hits_every_source_and_is_idempotent(tmp_path, monkeypatch):
    spine = {"match_id": MATCH_ID, "fd_match_id": 537388, "source_ids": SOURCE_IDS}
    archive_dir = _setup(monkeypatch, tmp_path, _match_handler, spine=spine)

    first = runner.invoke(cli.app, ["archive", "--match", MATCH_ID])
    assert first.exit_code == 0, first.output

    # every configured source appears; handler sources all wrote; nothing errored
    for sid in HANDLER_SOURCES:
        assert sid in first.output
    assert "fifa_pdf" in first.output
    assert "error:" not in first.output
    assert "skip: no " not in first.output  # all identifiers were present
    # each handler source reports a write on the first pass
    assert first.output.count("written (") == len(HANDLER_SOURCES)
    # fifa_pdf discovered via fifa_web, not run standalone
    assert "discovered + archived via fifa_web" in first.output

    # the FIFA report PDF was archived with its store-written sha256 sidecar
    sha_sidecars = list((archive_dir / MATCH_ID / "fifa_pdf").rglob("*.pdf.sha256"))
    assert len(sha_sidecars) == 1
    assert (archive_dir / MATCH_ID / "fifa_web").is_dir()

    # second run: identical content -> every source skipped (idempotent), no writes
    second = runner.invoke(cli.app, ["archive", "--match", MATCH_ID])
    assert second.exit_code == 0, second.output
    assert "written (" not in second.output
    assert second.output.count("skipped (idempotent)") == len(HANDLER_SOURCES)


def test_archive_match_skips_sources_without_identifiers(tmp_path, monkeypatch):
    # spine without a source_ids block: only fdorg (fd id derivable) can run
    spine = {"match_id": MATCH_ID, "fd_match_id": 537388}
    _setup(monkeypatch, tmp_path, _match_handler, spine=spine)

    result = runner.invoke(cli.app, ["archive", "--match", MATCH_ID])
    assert result.exit_code == 0, result.output
    assert "fdorg        written" in result.output
    assert "skip: no fifa_match_id in spine source_ids" in result.output
    assert "skip: no bbc_live_id in spine source_ids" in result.output


def test_archive_requires_exactly_one_selector(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path, _match_handler)
    both = runner.invoke(cli.app, ["archive", "--match", MATCH_ID, "--since", "2026-07-01"])
    assert both.exit_code == 2
    neither = runner.invoke(cli.app, ["archive"])
    assert neither.exit_code == 2


def test_archive_since_builds_wc_universe_and_filters(tmp_path, monkeypatch):
    fixtures = {
        "matches": [
            {"id": 100, "utcDate": "2026-06-11T16:00:00Z"},  # before --since
            {"id": 200, "utcDate": "2026-07-15T19:00:00Z"},  # kept
            {"id": 300, "utcDate": "2026-07-19T19:00:00Z"},  # kept
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "competitions/WC/matches" in url:
            return httpx.Response(200, json=fixtures)
        if "api.football-data.org/v4/matches/" in url:
            return httpx.Response(200, json=MATCH_JSON)
        return httpx.Response(404)

    # no spine files -> per match only fdorg runs (fd id from the fixture)
    _setup(monkeypatch, tmp_path, handler)

    result = runner.invoke(cli.app, ["archive", "--since", "2026-07-01"])
    assert result.exit_code == 0, result.output
    assert "2/3 WC matches" in result.output
    assert "archive match fd200" in result.output
    assert "archive match fd300" in result.output
    assert "fd100" not in result.output  # filtered out by date
