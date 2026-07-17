"""archive.org snapshot queue: submit source URLs to Wayback, drive the claim
``archive_status`` state machine (SPEC §3.2, §8 daily ``snapshot queue`` stage).

Every :class:`~wdp.claim.Claim` records the *source* URL it was parsed from
(``claim.url``). Those live pages rot after the tournament, so the snapshot queue
asks the Internet Archive's "Save Page Now" endpoint to capture each one and
records the resulting Wayback URL back onto the claim. This is the ONLY writer
allowed to mutate a claim after parse, and it may touch *only* the two SPEC §3.2
mutable fields:

    ``archive_status``  ``pending`` -> ``snapshotted`` on a successful capture
                        ``pending`` -> ``failed``       after retries are exhausted
    ``archived_url``    the Wayback URL, set on success (untouched on failure)

Everything else on the claim is immutable. A failed snapshot is *never* fatal to
the run (SPEC §8: "errors logged, never fatal") — it flips the claim to ``failed``
and moves on, so ``wdp snapshot --retry`` can pick it up on a later pass.

Offline-testable by construction: the HTTP client (a :class:`~wdp.archive.base.Fetcher`)
and the ``sleep`` used for backoff are both injected, so tests drive the retry
state machine with a ``MockTransport`` and a recording ``sleep`` — no network, no
real waiting. NEVER hits archive.org under test.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from time import sleep as _real_sleep
from typing import Callable, Iterable

import httpx

from wdp.archive.base import Fetcher, ForbiddenError
from wdp.claim import Claim

log = logging.getLogger(__name__)

#: Wayback "Save Page Now" endpoint; the source URL is appended verbatim.
WAYBACK_SAVE = "https://web.archive.org/save/"

#: Statuses worth retrying (transient): archive.org rate-limits (429) and its SPN
#: workers 5xx under load. A 403/404 is permanent — fail fast, don't hammer.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class SnapshotError(RuntimeError):
    """Raised internally when a URL could not be snapshotted after all retries.

    Never propagates out of :meth:`SnapshotQueue.process` — it is caught there and
    turned into an ``archive_status="failed"`` transition (non-fatal, SPEC §8).
    """


@dataclass
class SnapshotResult:
    """Per-run tally of the state-machine transitions (for CLI reporting)."""

    snapshotted: int = 0
    failed: int = 0
    skipped: int = 0
    attempts: int = 0
    failures: list[str] = field(default_factory=list)  # source URLs that failed


class SnapshotQueue:
    """Retrying Wayback snapshot queue driving the claim ``archive_status`` machine.

    Parameters make the retry/backoff behaviour fully injectable for offline tests:

    - ``fetcher``: the HTTP seam (a :class:`~wdp.archive.base.Fetcher`); swap in one
      built over ``httpx.MockTransport`` to serve 503s/200s without a network.
    - ``retries``: number of *additional* attempts after the first (so a URL gets up
      to ``retries + 1`` total attempts before it is declared ``failed``).
    - ``base_delay`` / ``backoff_factor``: exponential backoff — the delay before the
      k-th retry is ``base_delay * backoff_factor ** (k - 1)``.
    - ``sleep``: the wait function; inject a recorder so tests assert the backoff
      schedule without actually sleeping.
    """

    def __init__(
        self,
        fetcher: Fetcher | None = None,
        *,
        retries: int = 3,
        base_delay: float = 1.0,
        backoff_factor: float = 2.0,
        sleep: Callable[[float], None] = _real_sleep,
    ) -> None:
        self._fetcher = fetcher or Fetcher()
        self.retries = retries
        self.base_delay = base_delay
        self.backoff_factor = backoff_factor
        self._sleep = sleep

    # --- HTTP + retry -------------------------------------------------------

    def _archived_url(self, response: httpx.Response, source_url: str) -> str:
        """Derive the Wayback snapshot URL from a Save-Page-Now response.

        SPN returns the capture location in the ``Content-Location`` header
        (``/web/<timestamp>/<url>``); failing that the response's final URL is
        already a ``/web/`` capture. Fall back to the canonical save URL so the
        field is always a usable archive.org link.
        """
        content_location = response.headers.get("content-location")
        if content_location:
            return "https://web.archive.org" + content_location
        final = str(response.url)
        if "/web/" in final:
            return final
        return WAYBACK_SAVE + source_url

    def snapshot_url(self, source_url: str, result: SnapshotResult | None = None) -> str:
        """Snapshot one source URL, retrying transient failures with backoff.

        Returns the Wayback ``archived_url`` on success. Raises :class:`SnapshotError`
        once ``retries`` retries are exhausted (or immediately on a permanent status
        such as 403/404). Each retry is preceded by an exponential-backoff ``sleep``.
        """
        delay = self.base_delay
        last_exc: Exception | None = None
        for attempt in range(self.retries + 1):
            if result is not None:
                result.attempts += 1
            try:
                response = self._fetcher.get(WAYBACK_SAVE + source_url)
                return self._archived_url(response, source_url)
            except ForbiddenError as exc:  # 403 is permanent (SPEC §4): fail fast
                raise SnapshotError(f"forbidden snapshotting {source_url}") from exc
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status not in RETRYABLE_STATUS:
                    raise SnapshotError(
                        f"non-retryable {status} snapshotting {source_url}"
                    ) from exc
                last_exc = exc
            except httpx.RequestError as exc:  # connect/read/timeout: transient
                last_exc = exc

            if attempt < self.retries:
                self._sleep(delay)
                delay *= self.backoff_factor

        raise SnapshotError(
            f"snapshot of {source_url} failed after {self.retries + 1} attempt(s)"
        ) from last_exc

    # --- state machine over claims -----------------------------------------

    def _selected(self, claim: Claim, retry: bool) -> bool:
        """Which claims this pass touches.

        Default pass: only ``pending`` (never re-touch a ``snapshotted`` claim).
        ``--retry`` pass: ``pending`` *and* ``failed`` — so a URL that 503'd on an
        earlier run gets another chance and can recover to ``snapshotted``.
        """
        if retry:
            return claim.archive_status in ("pending", "failed")
        return claim.archive_status == "pending"

    @staticmethod
    def _mark_snapshotted(claim: Claim, archived_url: str) -> None:
        claim.archive_status = "snapshotted"
        claim.archived_url = archived_url

    @staticmethod
    def _mark_failed(claim: Claim) -> None:
        claim.archive_status = "failed"
        # archived_url is deliberately left untouched (SPEC §3.2: only these two
        # fields mutate, and a failed capture has no URL to record).

    def process(self, claims: Iterable[Claim], *, retry: bool = False) -> SnapshotResult:
        """Drive the ``archive_status`` machine over ``claims`` in place.

        Mutates ONLY ``archive_status`` / ``archived_url`` on each selected claim.
        URLs are de-duplicated within a run (many claims share one source page), so
        each distinct URL is snapshotted at most once per pass. A per-URL failure is
        logged and flips the claim to ``failed`` — it never aborts the batch.
        """
        result = SnapshotResult()
        cache: dict[str, str | None] = {}  # source_url -> archived_url | None(failed)
        for claim in claims:
            if not self._selected(claim, retry):
                result.skipped += 1
                continue
            url = claim.url
            if url in cache:
                archived = cache[url]
                if archived is None:
                    self._mark_failed(claim)
                    result.failed += 1
                else:
                    self._mark_snapshotted(claim, archived)
                    result.snapshotted += 1
                continue
            try:
                archived = self.snapshot_url(url, result)
            except SnapshotError as exc:
                log.warning("snapshot failed for %s: %s", url, exc)
                cache[url] = None
                result.failures.append(url)
                self._mark_failed(claim)
                result.failed += 1
                continue
            cache[url] = archived
            self._mark_snapshotted(claim, archived)
            result.snapshotted += 1
        return result
