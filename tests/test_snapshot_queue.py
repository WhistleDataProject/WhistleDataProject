"""archive.org snapshot queue: retry/backoff + archive_status state machine (M2 box 3).

Fully offline (SPEC §10): httpx is a MockTransport and the backoff ``sleep`` is a
recorder, so nothing waits and archive.org is never hit. Proves:
  - repeated 503s -> archive_status "failed" after exactly N retries, with the
    exponential backoff schedule recorded;
  - a re-run / ``--retry`` then recovers a failed item to "snapshotted";
  - ONLY archive_status + archived_url ever change on a claim;
  - a per-URL failure never aborts the batch;
  - the `wdp snapshot` CLI drives the same machine over committed data/claims.
"""

from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.archive.base import Fetcher, RateLimiter
from wdp.archive.snapshot import RETRYABLE_STATUS, SnapshotError, SnapshotQueue
from wdp.claim import (
    Claim,
    IncidentType,
    Minute,
    claims_to_jsonl,
    make_claim_id,
    read_claims_jsonl,
)

runner = CliRunner()


# --- helpers -----------------------------------------------------------------


class RecordingSleep:
    def __init__(self):
        self.delays: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def make_claim(
    url: str = "https://bbc.com/sport/football/live/abc",
    *,
    status: str = "pending",
    raw_text: str = "23 min: goal",
    source_id: str = "bbc",
) -> Claim:
    return Claim(
        claim_id=make_claim_id(source_id, "fd1", "23'", "goal", raw_text),
        source_id=source_id,
        url=url,
        archive_status=status,
        retrieved_at="2026-07-17T19:20:00Z",
        match_id="fd1",
        minute=Minute(period=1, minute=23),
        incident_type=IncidentType.GOAL,
        description="goal",
        raw_text=raw_text,
    )


def _always(status: int, *, headers: dict | None = None):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(status, headers=headers or {})

    handler.calls = calls  # type: ignore[attr-defined]
    return handler


# --- retry / backoff / failure ----------------------------------------------


def test_repeated_503s_fail_after_exactly_n_retries_with_backoff():
    handler = _always(503)
    sleep = RecordingSleep()
    queue = SnapshotQueue(
        fetcher=_fetcher_for(handler),
        retries=3,
        base_delay=1.0,
        backoff_factor=2.0,
        sleep=sleep,
    )
    claim = make_claim()

    result = queue.process([claim])

    # 3 retries => 4 total attempts, all 503.
    assert len(handler.calls) == 4
    assert result.attempts == 4
    # exponential backoff: one sleep before each of the 3 retries.
    assert sleep.delays == [1.0, 2.0, 4.0]
    # terminal state is 'failed'; archived_url untouched.
    assert claim.archive_status == "failed"
    assert claim.archived_url is None
    assert result.failed == 1 and result.snapshotted == 0


def test_success_snapshots_and_sets_archived_url():
    handler = _always(200, headers={"content-location": "/web/20260717/https://bbc.com/x"})
    sleep = RecordingSleep()
    queue = SnapshotQueue(fetcher=_fetcher_for(handler), sleep=sleep)
    claim = make_claim()

    result = queue.process([claim])

    assert len(handler.calls) == 1  # success on first attempt, no retries
    assert sleep.delays == []
    assert claim.archive_status == "snapshotted"
    assert claim.archived_url == "https://web.archive.org/web/20260717/https://bbc.com/x"
    assert result.snapshotted == 1


def test_retry_recovers_a_failed_claim():
    claim = make_claim()

    # Run 1: archive.org is down -> claim fails.
    fail_q = SnapshotQueue(fetcher=_fetcher_for(_always(503)), retries=2, sleep=lambda s: None)
    fail_q.process([claim])
    assert claim.archive_status == "failed"

    # A default (non-retry) pass must NOT touch a failed claim.
    ok_handler = _always(200, headers={"content-location": "/web/20260717/https://bbc.com/x"})
    ok_q = SnapshotQueue(fetcher=_fetcher_for(ok_handler), sleep=lambda s: None)
    ok_q.process([claim], retry=False)
    assert claim.archive_status == "failed"
    assert ok_handler.calls == []  # skipped, no HTTP

    # --retry re-processes failed items and recovers them.
    ok_q.process([claim], retry=True)
    assert claim.archive_status == "snapshotted"
    assert claim.archived_url == "https://web.archive.org/web/20260717/https://bbc.com/x"


def test_only_archive_fields_mutate():
    handler = _always(200, headers={"content-location": "/web/20260717/https://bbc.com/x"})
    queue = SnapshotQueue(fetcher=_fetcher_for(handler), sleep=lambda s: None)
    claim = make_claim()
    before = claim.model_dump()

    queue.process([claim])
    after = claim.model_dump()

    changed = {k for k in before if before[k] != after[k]}
    assert changed == {"archive_status", "archived_url"}


def test_failure_does_not_abort_the_batch():
    # First claim's URL always 503s; the other two succeed.
    bad_url = "https://bbc.com/sport/football/live/DOWN"

    def handler(request: httpx.Request) -> httpx.Response:
        if "DOWN" in str(request.url):
            return httpx.Response(503)
        return httpx.Response(200, headers={"content-location": "/web/20260717/ok"})

    queue = SnapshotQueue(
        fetcher=_fetcher_for(handler), retries=1, sleep=lambda s: None
    )
    claims = [
        make_claim(url=bad_url, raw_text="1"),
        make_claim(url="https://bbc.com/ok/a", raw_text="2"),
        make_claim(url="https://bbc.com/ok/b", raw_text="3"),
    ]

    result = queue.process(claims)

    assert [c.archive_status for c in claims] == ["failed", "snapshotted", "snapshotted"]
    assert result.failed == 1 and result.snapshotted == 2
    assert bad_url in result.failures


def test_non_retryable_status_fails_fast():
    handler = _always(404)
    sleep = RecordingSleep()
    queue = SnapshotQueue(fetcher=_fetcher_for(handler), retries=3, sleep=sleep)
    claim = make_claim()

    queue.process([claim])

    assert len(handler.calls) == 1  # 404 is permanent: no retries
    assert sleep.delays == []
    assert claim.archive_status == "failed"


def test_403_fails_fast():
    handler = _always(403)
    queue = SnapshotQueue(fetcher=_fetcher_for(handler), retries=3, sleep=lambda s: None)
    claim = make_claim()
    queue.process([claim])
    assert len(handler.calls) == 1
    assert claim.archive_status == "failed"


def test_shared_url_snapshotted_once_per_run():
    handler = _always(200, headers={"content-location": "/web/20260717/shared"})
    queue = SnapshotQueue(fetcher=_fetcher_for(handler), sleep=lambda s: None)
    url = "https://bbc.com/sport/football/live/shared"
    claims = [make_claim(url=url, raw_text=str(i)) for i in range(3)]

    queue.process(claims)

    # de-duplicated: one HTTP call, all three claims snapshotted with same url.
    assert len(handler.calls) == 1
    assert all(c.archive_status == "snapshotted" for c in claims)
    assert {c.archived_url for c in claims} == {"https://web.archive.org/web/20260717/shared"}


def test_snapshot_url_raises_on_exhaustion():
    queue = SnapshotQueue(fetcher=_fetcher_for(_always(503)), retries=1, sleep=lambda s: None)
    with pytest.raises(SnapshotError):
        queue.snapshot_url("https://bbc.com/x")


def test_retryable_status_set_is_transient_5xx_and_429():
    assert 503 in RETRYABLE_STATUS and 429 in RETRYABLE_STATUS
    assert 404 not in RETRYABLE_STATUS and 403 not in RETRYABLE_STATUS


# --- CLI: wdp snapshot -------------------------------------------------------


def _write_claims(claims_dir: Path, match: str, claims):
    d = claims_dir / match
    d.mkdir(parents=True, exist_ok=True)
    (d / "claims.jsonl").write_text(claims_to_jsonl(claims), encoding="utf-8")


def test_cli_snapshot_advances_pending_to_snapshotted(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CLAIMS_DIR", tmp_path)
    monkeypatch.setattr(cli, "_snapshot_sleep", lambda s: None)
    handler = _always(200, headers={"content-location": "/web/20260717/x"})
    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(handler))
    _write_claims(tmp_path, "fd1", [make_claim(raw_text="a"), make_claim(url="https://bbc.com/b", raw_text="b")])

    result = runner.invoke(cli.app, ["snapshot"])
    assert result.exit_code == 0, result.output

    out_claims = read_claims_jsonl(tmp_path / "fd1" / "claims.jsonl")
    assert all(c.archive_status == "snapshotted" for c in out_claims)
    assert all(c.archived_url for c in out_claims)
    assert "snapshotted=2" in result.output


def test_cli_snapshot_retry_recovers_after_503(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CLAIMS_DIR", tmp_path)
    monkeypatch.setattr(cli, "_snapshot_sleep", lambda s: None)

    # A stateful transport: "down" until we flip it, then healthy.
    state = {"up": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["up"]:
            return httpx.Response(200, headers={"content-location": "/web/20260717/x"})
        return httpx.Response(503)

    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(handler))
    monkeypatch.setattr(cli, "SNAPSHOT_RETRIES", 2)
    _write_claims(tmp_path, "fd1", [make_claim(raw_text="a")])

    # First run: archive.org down -> claim ends 'failed'.
    r1 = runner.invoke(cli.app, ["snapshot", "--retries", "2"])
    assert r1.exit_code == 0, r1.output
    assert read_claims_jsonl(tmp_path / "fd1" / "claims.jsonl")[0].archive_status == "failed"
    assert "failed=1" in r1.output

    # Wayback recovers; --retry re-attempts the failed claim and it succeeds.
    state["up"] = True
    r2 = runner.invoke(cli.app, ["snapshot", "--retry"])
    assert r2.exit_code == 0, r2.output
    recovered = read_claims_jsonl(tmp_path / "fd1" / "claims.jsonl")[0]
    assert recovered.archive_status == "snapshotted"
    assert recovered.archived_url == "https://web.archive.org/web/20260717/x"
    assert "snapshotted=1" in r2.output


def test_cli_snapshot_empty_dir_is_clean_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CLAIMS_DIR", tmp_path)
    monkeypatch.setattr(cli, "_snapshot_sleep", lambda s: None)
    monkeypatch.setattr(cli, "_build_fetcher", lambda: _fetcher_for(_always(200)))
    result = runner.invoke(cli.app, ["snapshot"])
    assert result.exit_code == 0, result.output
    assert "snapshotted=0" in result.output
