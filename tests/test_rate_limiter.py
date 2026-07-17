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
