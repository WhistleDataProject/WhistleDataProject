"""Archive fetch core: politeness rules per SPEC §4.

1 request/second/domain, identified user agent, no retries against 403s.
"""

import time
from urllib.parse import urlsplit

import httpx

USER_AGENT = (
    "WhistleDataProject/0.1 "
    "(+https://github.com/WhistleDataProject/whistle-data-project)"
)


class ForbiddenError(RuntimeError):
    """403 received; SPEC §4 forbids retrying these."""


class RateLimiter:
    """Enforces a minimum interval between requests to the same domain."""

    def __init__(
        self,
        min_interval: float = 1.0,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last_request: dict[str, float] = {}

    def wait(self, domain: str) -> None:
        last = self._last_request.get(domain)
        if last is not None:
            remaining = self._min_interval - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request[domain] = self._clock()


class Fetcher:
    """HTTP GET with per-domain rate limiting and the politeness contract."""

    def __init__(self, limiter: RateLimiter | None = None, client: httpx.Client | None = None):
        self._limiter = limiter or RateLimiter()
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=30.0,
            follow_redirects=True,
        )

    def get(self, url: str, **kwargs) -> httpx.Response:
        self._limiter.wait(urlsplit(url).netloc)
        response = self._client.get(url, **kwargs)
        if response.status_code == 403:
            raise ForbiddenError(f"403 from {url}; not retried")
        response.raise_for_status()
        return response
