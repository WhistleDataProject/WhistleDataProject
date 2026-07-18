"""Archive fetch core: politeness rules per SPEC §4.

1 request/second/domain, identified user agent, no retries against 403s. Some
APIs advertise a stricter budget than the default: the football-data.org free
tier is ~10 req/min, so it gets a wider per-domain minimum interval, and a 429
(rate limited) is honored — wait out the advertised reset window, then retry —
rather than treated as a hard failure. A 403 is still never retried (SPEC §4).
"""

import time
from urllib.parse import urlsplit

import httpx

USER_AGENT = (
    "WhistleDataProject/0.1 "
    "(+https://github.com/WhistleDataProject/whistle-data-project)"
)

#: Per-domain minimum request spacing (seconds). Domains not listed use the
#: RateLimiter's default interval (1s, SPEC §4). football-data.org's free tier is
#: ~10 req/min, so 1 req/sec bursts trip its 429 after ~10 calls; 6.5s keeps a
#: rolling minute just under the cap (10 * 6.5s = 65s > the 60s reset window).
DOMAIN_MIN_INTERVALS: dict[str, float] = {
    "api.football-data.org": 6.5,
}
#: Honor an HTTP 429's reset window this many times before surfacing the error.
MAX_RATE_LIMIT_RETRIES = 3
#: Upper bound on a single 429 backoff wait (seconds), guarding a bogus header.
MAX_RATE_LIMIT_WAIT = 65.0
#: Response headers that carry "seconds until you may retry", in priority order.
#: football-data.org uses X-RequestCounter-Reset; Retry-After is the standard.
_RATE_LIMIT_RESET_HEADERS = ("X-RequestCounter-Reset", "Retry-After")


class ForbiddenError(RuntimeError):
    """403 received; SPEC §4 forbids retrying these."""


class RateLimiter:
    """Enforces a minimum interval between requests to the same domain.

    ``domain_intervals`` overrides the default interval for specific domains
    (e.g. a stricter API budget); unlisted domains use ``min_interval``.
    """

    def __init__(
        self,
        min_interval: float = 1.0,
        domain_intervals: dict[str, float] | None = None,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        self._min_interval = min_interval
        self._domain_intervals = dict(domain_intervals or {})
        self._clock = clock
        self._sleep = sleep
        self._last_request: dict[str, float] = {}

    def _interval_for(self, domain: str) -> float:
        return self._domain_intervals.get(domain, self._min_interval)

    def wait(self, domain: str) -> None:
        last = self._last_request.get(domain)
        if last is not None:
            remaining = self._interval_for(domain) - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request[domain] = self._clock()


class Fetcher:
    """HTTP GET with per-domain rate limiting and the politeness contract."""

    def __init__(
        self,
        limiter: RateLimiter | None = None,
        client: httpx.Client | None = None,
        sleep=time.sleep,
        max_rate_limit_retries: int = MAX_RATE_LIMIT_RETRIES,
    ):
        self._limiter = limiter or RateLimiter(domain_intervals=DOMAIN_MIN_INTERVALS)
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=30.0,
            follow_redirects=True,
        )
        self._sleep = sleep
        self._max_rate_limit_retries = max_rate_limit_retries

    def get(self, url: str, **kwargs) -> httpx.Response:
        domain = urlsplit(url).netloc
        attempt = 0
        while True:
            self._limiter.wait(domain)
            response = self._client.get(url, **kwargs)
            if response.status_code == 403:
                raise ForbiddenError(f"403 from {url}; not retried")
            if (
                response.status_code == 429
                and attempt < self._max_rate_limit_retries
            ):
                attempt += 1
                self._sleep(self._retry_after_seconds(response))
                continue
            response.raise_for_status()
            return response

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float:
        """Seconds to wait before retrying a 429, from the reset/Retry-After header.

        Falls back to a full minute window when no usable header is present, and
        is always capped at :data:`MAX_RATE_LIMIT_WAIT`.
        """
        for header in _RATE_LIMIT_RESET_HEADERS:
            value = (response.headers.get(header) or "").strip()
            if value.isdigit():
                return min(float(value), MAX_RATE_LIMIT_WAIT)
        return MAX_RATE_LIMIT_WAIT
