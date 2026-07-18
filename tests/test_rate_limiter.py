"""M0 acceptance: politeness rules verifiably enforced (SPEC §4)."""

import httpx
import pytest

from wdp.archive.base import Fetcher, ForbiddenError, RateLimiter


class FakeTime:
    def __init__(self):
        self.now = 100.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_limiter():
    fake = FakeTime()
    return RateLimiter(min_interval=1.0, clock=fake.clock, sleep=fake.sleep), fake


def test_first_request_does_not_wait():
    limiter, fake = make_limiter()
    limiter.wait("example.com")
    assert fake.sleeps == []


def test_burst_to_same_domain_waits_out_the_interval():
    limiter, fake = make_limiter()
    limiter.wait("example.com")
    fake.now += 0.3
    limiter.wait("example.com")
    assert fake.sleeps == [pytest.approx(0.7)]


def test_different_domains_do_not_block_each_other():
    limiter, fake = make_limiter()
    limiter.wait("example.com")
    limiter.wait("other.org")
    assert fake.sleeps == []


def test_no_wait_after_interval_elapsed():
    limiter, fake = make_limiter()
    limiter.wait("example.com")
    fake.now += 1.5
    limiter.wait("example.com")
    assert fake.sleeps == []


def test_403_raises_and_is_not_retried():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(403)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    limiter, _ = make_limiter()
    fetcher = Fetcher(limiter=limiter, client=client)

    with pytest.raises(ForbiddenError):
        fetcher.get("https://example.com/blocked")
    assert len(calls) == 1


def test_per_domain_interval_overrides_default():
    fake = FakeTime()
    limiter = RateLimiter(
        min_interval=1.0,
        domain_intervals={"api.football-data.org": 6.5},
        clock=fake.clock,
        sleep=fake.sleep,
    )
    limiter.wait("api.football-data.org")
    fake.now += 0.3
    limiter.wait("api.football-data.org")
    # the wider per-domain budget is enforced, not the 1s default
    assert fake.sleeps == [pytest.approx(6.2)]


def test_429_honors_reset_header_then_retries():
    responses = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if len(responses) == 0:
            responses.append("429")
            return httpx.Response(429, headers={"X-RequestCounter-Reset": "60"})
        responses.append("200")
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    limiter, _ = make_limiter()
    fetcher = Fetcher(limiter=limiter, client=client, sleep=sleeps.append)

    resp = fetcher.get("https://api.football-data.org/v4/matches/1")
    assert resp.status_code == 200
    assert responses == ["429", "200"]
    assert sleeps == [60.0]  # waited out the advertised reset window


def test_429_gives_up_after_max_retries():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(429, headers={"X-RequestCounter-Reset": "1"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    limiter, _ = make_limiter()
    fetcher = Fetcher(
        limiter=limiter, client=client, sleep=lambda s: None, max_rate_limit_retries=2
    )

    with pytest.raises(httpx.HTTPStatusError):
        fetcher.get("https://api.football-data.org/v4/matches/1")
    assert len(calls) == 3  # initial + 2 retries, then surfaced
