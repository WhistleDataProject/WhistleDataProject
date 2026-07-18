"""Per-source id resolver: discover press ids into ``spine.source_ids`` (SPEC §2/§4).

The press fetchers (espn/tsdb/wikipedia/guardian/bbc) each need a per-match
identifier that is NOT derivable from the football-data.org spine — an ESPN event
id, a TheSportsDB event id, a Wikipedia page title, a Guardian dated slug, a BBC
cps asset id. Without them, ``wdp archive`` / ``wdp backfill`` fetch spine-only for
the whole 104-match universe (every press source ``skip: no <id> in spine
source_ids``) and no reviewable clusters are ever built. This module closes that
gap: each resolver hits a public *search/scoreboard* endpoint through the shared
rate-limited :class:`wdp.archive.base.Fetcher` and matches the day's fixtures to
the spine by (date, team names), returning the discovered id.

Discovery endpoints (search indexes, not per-match raw) are NOT archived — they
are the map that points at the per-match pages, which the fetchers then archive.
Team-name matching reuses :func:`wdp.entities.normalize_name` (accent/case/spacing
folding) and is deliberately conservative: it requires BOTH teams to match (in
either orientation) before accepting an event. A resolver that finds no match
returns ``value=None`` — a legitimate, recorded GAP (e.g. TheSportsDB's sparse
WC-2026 coverage, or a Guardian key that is not configured). It NEVER fabricates
an id.

Confidence tiers (see the issue design + ``rules/sources.yaml``):
  espn       HIGH  — public scoreboard JSON, no key.
  tsdb       HIGH  — public eventsday JSON (dev key ``123``); sparse -> many None.
  wikipedia  HIGH group / MED knockout — title derived from the spine ``group``,
             verified with a REST-summary 200 check.
  guardian   MED   — Guardian Open Platform search; needs ``GUARDIAN_API_KEY``
             (SPEC §9). Reports a gap when the key is unset.
  bbc        LOW   — no public search API, so the fixtures page is scraped and
             matched by team names. Fragile (markup drift), but in the default set.

Everything here is offline-testable: each resolver is exercised against an
archived search-response payload via ``httpx.MockTransport`` (same pattern as the
fetchers), so the suite passes with mocked httpx and no network.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date as _date, timedelta

from wdp.archive.base import Fetcher
from wdp.entities import normalize_name

# --- discovery endpoints (search indexes; module constants, not per-match raw) ---
ESPN_SCOREBOARD = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/fifa.world/"
    "scoreboard?dates={date_compact}"
)
TSDB_EVENTSDAY = (
    "https://www.thesportsdb.com/api/v1/json/{tsdb_key}/eventsday.php?d={date}&s=Soccer"
)
WIKIPEDIA_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{page_title}"
GUARDIAN_SEARCH = (
    "https://content.guardianapis.com/search?tag=football/football"
    "&from-date={date}&to-date={date}&page-size=50&api-key={api_key}"
)
BBC_FIXTURES = "https://www.bbc.com/sport/football/scores-fixtures/{date}"
#: Public TheSportsDB developer key when ``WDP_TSDB_KEY`` is unset (mirrors tsdb.py).
TSDB_DEFAULT_KEY = "123"
#: Resolvers run by ``wdp resolve`` when ``--source`` is not given.
DEFAULT_RESOLVERS: tuple[str, ...] = ("espn", "tsdb", "wikipedia", "guardian", "bbc")


@dataclass(frozen=True)
class Resolution:
    """Outcome of one source resolver for one match.

    ``value`` is the discovered id (a string) or ``None`` for a recorded gap;
    ``key`` is the ``spine.source_ids`` field it fills (e.g. ``espn_event_id``);
    ``reason`` is ``"resolved"`` or a short human-readable gap explanation.
    """

    source_id: str
    key: str
    value: str | None
    reason: str

    @property
    def resolved(self) -> bool:
        return self.value is not None


# --- team-name matching (conservative; reuses SPEC §2 normalization) -----------


def _team_keys(team: dict) -> set[str]:
    """Normalized name forms for a spine team (name / short_name / tla)."""
    names = [team.get("name"), team.get("short_name"), team.get("tla")]
    return {normalize_name(n) for n in names if n}


def _name_matches(candidate: str | None, keys: set[str]) -> bool:
    """True if ``candidate`` folds to one of ``keys`` (exact or whole-token subset).

    Token-subset (not substring) so ``"Cape Verde Islands"`` matches the spine's
    ``"Cape Verde"`` short name, while single-token abbreviations never collide by
    accident.
    """
    ck = normalize_name(candidate)
    if not ck:
        return False
    if ck in keys:
        return True
    ctok = set(ck.split())
    for k in keys:
        ktok = set(k.split())
        if ctok and ktok and (ctok <= ktok or ktok <= ctok):
            return True
    return False


def _pair_matches(
    home_cand: str | None,
    away_cand: str | None,
    home_keys: set[str],
    away_keys: set[str],
) -> bool:
    """True if the two candidate names match the spine pair in either orientation."""
    return (
        _name_matches(home_cand, home_keys) and _name_matches(away_cand, away_keys)
    ) or (
        _name_matches(home_cand, away_keys) and _name_matches(away_cand, home_keys)
    )


def _match_date(spine: dict) -> str | None:
    """The ISO calendar date (YYYY-MM-DD) of the match, or None."""
    utc = spine.get("utc_date") or ""
    return utc[:10] if len(utc) >= 10 else None


# --- per-source resolvers ------------------------------------------------------


def _espn_candidate_dates(date: str) -> list[str]:
    """Compact scoreboard dates to try for a match on UTC ``date`` (YYYY-MM-DD).

    ESPN buckets its scoreboard by US calendar date; a late-UTC kickoff lands on
    the *previous* US day. Every WC-2026 venue is behind UTC, so the match is on
    either the UTC date or the day before — check the UTC date first (covers most),
    fall back to the day before (covers night kickoffs), and never later.
    """
    base = _date(int(date[:4]), int(date[5:7]), int(date[8:10]))
    return [base.strftime("%Y%m%d"), (base - timedelta(days=1)).strftime("%Y%m%d")]


def resolve_espn(spine: dict, fetcher: Fetcher) -> Resolution:
    """ESPN event id from the fifa.world scoreboard, matched by date + teams (HIGH)."""
    key = "espn_event_id"
    date = _match_date(spine)
    if not date:
        return Resolution("espn", key, None, "no utc_date in spine")
    home_keys = _team_keys(spine.get("home_team") or {})
    away_keys = _team_keys(spine.get("away_team") or {})
    candidates = _espn_candidate_dates(date)
    errors: list[str] = []
    for compact in candidates:
        url = ESPN_SCOREBOARD.format(date_compact=compact)
        try:
            data = fetcher.get(url).json()
        except Exception as exc:  # network/HTTP: try the next date, gap if all fail
            errors.append(type(exc).__name__)
            continue
        for event in data.get("events") or []:
            for comp in event.get("competitions") or []:
                names = [
                    (c.get("team") or {}).get("displayName")
                    for c in comp.get("competitors") or []
                ]
                names = [n for n in names if n]
                if len(names) >= 2 and _pair_matches(
                    names[0], names[1], home_keys, away_keys
                ):
                    return Resolution("espn", key, str(event.get("id")), "resolved")
    if len(errors) == len(candidates):  # every candidate date failed to fetch
        return Resolution("espn", key, None, f"fetch error: {', '.join(errors)}")
    return Resolution("espn", key, None, f"no matching event near {date}")


def resolve_tsdb(
    spine: dict, fetcher: Fetcher, tsdb_key: str | None = None
) -> Resolution:
    """TheSportsDB event id from the eventsday index (HIGH; sparse -> often None)."""
    key = "tsdb_event_id"
    date = _match_date(spine)
    if not date:
        return Resolution("tsdb", key, None, "no utc_date in spine")
    tsdb_key = tsdb_key or os.environ.get("WDP_TSDB_KEY") or TSDB_DEFAULT_KEY
    url = TSDB_EVENTSDAY.format(tsdb_key=tsdb_key, date=date)
    try:
        data = fetcher.get(url).json()
    except Exception as exc:
        return Resolution("tsdb", key, None, f"fetch error: {type(exc).__name__}: {exc}")
    home_keys = _team_keys(spine.get("home_team") or {})
    away_keys = _team_keys(spine.get("away_team") or {})
    for event in data.get("events") or []:  # eventsday returns null when empty
        if _pair_matches(
            event.get("strHomeTeam"), event.get("strAwayTeam"), home_keys, away_keys
        ):
            return Resolution("tsdb", key, str(event.get("idEvent")), "resolved")
    return Resolution("tsdb", key, None, f"no tsdb event on {date} (sparse coverage)")


def resolve_wikipedia(spine: dict, fetcher: Fetcher) -> Resolution:
    """Wikipedia page title for the match report, verified via REST summary 200.

    Group stage lives in the group page (``GROUP_L`` -> ``2026_FIFA_World_Cup_
    Group_L``); knockout reports vary, so the shared knockout-stage page is the
    fallback candidate. Each candidate is accepted only if its REST summary is 200.
    """
    key = "page_title"
    candidates: list[str] = []
    group = spine.get("group")
    if group:
        letter = str(group).rsplit("_", 1)[-1]
        candidates.append(f"2026_FIFA_World_Cup_Group_{letter}")
    stage = (spine.get("stage") or "").upper()
    if stage and stage != "GROUP_STAGE":
        candidates.append("2026_FIFA_World_Cup_knockout_stage")
    if not candidates:
        return Resolution("wikipedia", key, None, "no group/stage in spine")
    for title in candidates:
        url = WIKIPEDIA_SUMMARY.format(page_title=title)
        try:
            resp = fetcher.get(url)  # raises for non-200 (page absent)
        except Exception:
            continue
        if resp.status_code == 200:
            return Resolution("wikipedia", key, title, "resolved")
    return Resolution(
        "wikipedia", key, None, f"no verifiable page (tried {', '.join(candidates)})"
    )


def resolve_guardian(
    spine: dict, fetcher: Fetcher, api_key: str | None = None
) -> Resolution:
    """Guardian dated slug from the Open Platform search (MED; needs a key).

    The Guardian article id IS the dated slug path (``football/live/2026/jun/17/
    england-v-croatia-...``); ``guardian_path`` is its tail after ``football/live/``.
    An unset ``GUARDIAN_API_KEY`` is a recorded gap, not an error.
    """
    key = "guardian_path"
    api_key = api_key or os.environ.get("GUARDIAN_API_KEY")
    if not api_key:
        return Resolution("guardian", key, None, "GUARDIAN_API_KEY not set (SPEC §9)")
    date = _match_date(spine)
    if not date:
        return Resolution("guardian", key, None, "no utc_date in spine")
    url = GUARDIAN_SEARCH.format(date=date, api_key=api_key)
    try:
        data = fetcher.get(url).json()
    except Exception as exc:
        return Resolution("guardian", key, None, f"fetch error: {type(exc).__name__}: {exc}")
    home_keys = _team_keys(spine.get("home_team") or {})
    away_keys = _team_keys(spine.get("away_team") or {})
    marker = "football/live/"
    for result in (data.get("response") or {}).get("results") or []:
        article_id = result.get("id") or ""
        if marker not in article_id:
            continue
        # The slug is the human title; fold "england-v-croatia-..." into a token bag
        # and require a name form of BOTH teams to appear.
        slug = article_id.split(marker, 1)[1]
        tokens = set(normalize_name(slug.replace("/", " ").replace("-", " ")).split())
        if _keys_present(tokens, home_keys) and _keys_present(tokens, away_keys):
            return Resolution("guardian", key, slug, "resolved")
    return Resolution("guardian", key, None, f"no matching live blog on {date}")


def _keys_present(tokens: set[str], keys: set[str]) -> bool:
    """True if some name form in ``keys`` has all its tokens present in ``tokens``."""
    for k in keys:
        ktok = set(k.split())
        if ktok and ktok <= tokens:
            return True
    return False


def _bbc_candidate_dates(date: str) -> list[str]:
    """Fixtures-page dates (YYYY-MM-DD) to try for a match on UTC ``date``.

    BBC groups its fixtures page by UK time (UTC in winter, UTC+1 in summer), so a
    late-UTC kickoff can land on the UTC date or the *next* day — check both.
    """
    base = _date(int(date[:4]), int(date[5:7]), int(date[8:10]))
    return [date, (base + timedelta(days=1)).isoformat()]


def _bbc_match_blocks(html: str) -> list[tuple[str, str]]:
    """(cps live id, visible-text) for each match block on a BBC fixtures page.

    Each fixture is an ``<li data-tipo-topic-id="{cps_id}">`` whose text carries
    both team names; splitting on that attribute yields one block per match. This
    is deliberately shallow HTML scraping (BBC has no public fixtures API) — the
    LOW-confidence path in the confidence tiers above.
    """
    blocks: list[tuple[str, str]] = []
    for chunk in html.split('data-tipo-topic-id="')[1:]:
        m = re.match(r"([a-z0-9]{8,})\"", chunk)
        if not m:
            continue
        text = re.sub(r"<[^>]+>", " ", chunk[:2000])  # team names sit near the top
        blocks.append((m.group(1), re.sub(r"\s+", " ", text)))
    return blocks


def resolve_bbc(spine: dict, fetcher: Fetcher) -> Resolution:
    """BBC live-text cps id by scraping the fixtures page for the date (LOW).

    No public search API exists, so the fixtures page is scraped and each match
    block matched to the spine by team names. Fragile by nature — a miss (markup
    drift, an unlisted match) is a recorded gap, never a fabricated id.
    """
    key = "bbc_live_id"
    date = _match_date(spine)
    if not date:
        return Resolution("bbc", key, None, "no utc_date in spine")
    home_keys = _team_keys(spine.get("home_team") or {})
    away_keys = _team_keys(spine.get("away_team") or {})
    candidates = _bbc_candidate_dates(date)
    errors: list[str] = []
    for day in candidates:
        try:
            html = fetcher.get(BBC_FIXTURES.format(date=day)).text
        except Exception as exc:  # network/HTTP: try next date, gap if all fail
            errors.append(type(exc).__name__)
            continue
        for cps_id, text in _bbc_match_blocks(html):
            tokens = set(normalize_name(text).split())
            if _keys_present(tokens, home_keys) and _keys_present(tokens, away_keys):
                return Resolution("bbc", key, cps_id, "resolved")
    if len(errors) == len(candidates):
        return Resolution("bbc", key, None, f"fetch error: {', '.join(errors)}")
    return Resolution("bbc", key, None, f"no matching fixture near {date}")


# --- orchestrator --------------------------------------------------------------

_RESOLVERS = {
    "espn": resolve_espn,
    "tsdb": resolve_tsdb,
    "wikipedia": resolve_wikipedia,
    "guardian": resolve_guardian,
    "bbc": resolve_bbc,
}


def available_resolvers() -> tuple[str, ...]:
    """Names of every implemented resolver (superset of the default set)."""
    return tuple(_RESOLVERS)


def resolve_spine_source_ids(
    spine: dict,
    fetcher: Fetcher | None = None,
    only: tuple[str, ...] | list[str] | None = None,
) -> list[Resolution]:
    """Run the configured resolvers over ``spine``; return one Resolution each.

    ``only`` restricts the run to those resolver names (default: the espn/tsdb/
    wikipedia/guardian set). Does not mutate ``spine`` — the CLI merges resolved
    ids into ``source_ids`` and writes the spine back.
    """
    fetcher = fetcher or Fetcher()
    names = tuple(only) if only else DEFAULT_RESOLVERS
    results: list[Resolution] = []
    for name in names:
        resolver = _RESOLVERS.get(name)
        if resolver is None:
            results.append(
                Resolution(name, name, None, f"unknown resolver {name!r}")
            )
            continue
        results.append(resolver(spine, fetcher))
    return results
