"""Source-id resolvers: discover press ids into spine.source_ids (SPEC §2/§4).

Deterministic + offline: every resolver is exercised against an archived
search-response payload via ``httpx.MockTransport`` (same pattern as the fetchers),
so the suite passes with no network. Payload shapes are trimmed captures of the
real ESPN scoreboard / TheSportsDB eventsday / Guardian search / Wikipedia REST
endpoints (verified live 2026-07-18 against WC-2026 fixtures).
"""

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.resolve import (
    DEFAULT_RESOLVERS,
    resolve_bbc,
    resolve_espn,
    resolve_guardian,
    resolve_spine_source_ids,
    resolve_tsdb,
    resolve_wikipedia,
)


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


# England v Croatia, group-stage (real fd537409 shape; source_ids intentionally absent).
SPINE = {
    "match_id": "fd537409",
    "utc_date": "2026-06-17T19:00:00Z",
    "stage": "GROUP_STAGE",
    "group": "GROUP_L",
    "home_team": {"name": "England", "short_name": "England", "tla": "ENG"},
    "away_team": {"name": "Croatia", "short_name": "Croatia", "tla": "CRO"},
}

# Trimmed ESPN scoreboard capture for 2026-06-17 (two events; the second matches).
ESPN_SCOREBOARD = {
    "events": [
        {
            "id": "760431",
            "competitions": [
                {
                    "competitors": [
                        {"homeAway": "home", "team": {"displayName": "Austria"}},
                        {"homeAway": "away", "team": {"displayName": "Jordan"}},
                    ]
                }
            ],
        },
        {
            "id": "760437",
            "competitions": [
                {
                    "competitors": [
                        {"homeAway": "home", "team": {"displayName": "England"}},
                        {"homeAway": "away", "team": {"displayName": "Croatia"}},
                    ]
                }
            ],
        },
    ]
}

# Trimmed TheSportsDB eventsday capture for 2026-06-17.
TSDB_EVENTSDAY = {
    "events": [
        {
            "idEvent": "2391741",
            "strHomeTeam": "Austria",
            "strAwayTeam": "Jordan",
            "strLeague": "FIFA World Cup",
        },
        {
            "idEvent": "2391743",
            "strHomeTeam": "England",
            "strAwayTeam": "Croatia",
            "strLeague": "FIFA World Cup",
        },
    ]
}

GUARDIAN_SEARCH = {
    "response": {
        "results": [
            {"id": "football/2026/jun/17/some-preview-article"},
            {
                "id": "football/live/2026/jun/17/"
                "england-v-croatia-world-cup-2026-live-updates"
            },
        ]
    }
}

# Trimmed BBC fixtures-page markup: two match blocks keyed by data-tipo-topic-id
# (the live cps id), each carrying both team names as visible text.
BBC_FIXTURES_HTML = (
    '<ul><li data-tipo-topic-id="ckg78g6pnyzt" class="x">'
    '<a href="/sport/football/live/ckg78g6pnyzt">'
    "<span>Argentina 3 , Algeria 0 at Full time</span></a></li>"
    '<li data-tipo-topic-id="cp36z3qpzrxt" class="x">'
    '<a href="/sport/football/live/cp36z3qpzrxt">'
    "<span>England 4 , Croatia 2 at Full time</span></a></li></ul>"
)


def test_espn_resolves_event_id_by_date_and_teams():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        # match on the UTC date (queried first); empty on other dates
        if "dates=20260617" in str(request.url):
            return httpx.Response(200, json=ESPN_SCOREBOARD)
        return httpx.Response(200, json={"events": []})

    r = resolve_espn(SPINE, _fetcher_for(handler))
    assert r.resolved
    assert r.key == "espn_event_id"
    assert r.value == "760437"
    # the UTC date is tried first, so a same-day match needs just one request
    assert "dates=20260617" in seen[0]


def test_espn_resolves_when_match_bucketed_to_previous_us_day():
    # late-UTC kickoff: ESPN files it under the day BEFORE the UTC date.
    late = {**SPINE, "utc_date": "2026-06-19T01:00:00Z"}

    def handler(request):
        if "dates=20260618" in str(request.url):  # the previous US day
            return httpx.Response(200, json=ESPN_SCOREBOARD)
        return httpx.Response(200, json={"events": []})  # nothing on the UTC date

    r = resolve_espn(late, _fetcher_for(handler))
    assert r.resolved
    assert r.value == "760437"


def test_espn_gap_when_no_event_matches():
    empty = {"events": [ESPN_SCOREBOARD["events"][0]]}  # only Austria v Jordan

    def handler(request):
        return httpx.Response(200, json=empty)

    r = resolve_espn(SPINE, _fetcher_for(handler))
    assert not r.resolved
    assert r.value is None
    assert "no matching event" in r.reason


def test_tsdb_resolves_event_id():
    def handler(request):
        assert "eventsday.php?d=2026-06-17" in str(request.url)
        assert "/json/123/" in str(request.url)  # public dev key default
        return httpx.Response(200, json=TSDB_EVENTSDAY)

    r = resolve_tsdb(SPINE, _fetcher_for(handler))
    assert r.resolved
    assert r.key == "tsdb_event_id"
    assert r.value == "2391743"


def test_tsdb_gap_on_sparse_null_events():
    def handler(request):
        return httpx.Response(200, json={"events": None})  # TSDB's empty-day shape

    r = resolve_tsdb(SPINE, _fetcher_for(handler))
    assert r.value is None
    assert "sparse" in r.reason


def test_wikipedia_derives_group_page_and_verifies_200():
    def handler(request):
        assert "2026_FIFA_World_Cup_Group_L" in str(request.url)
        return httpx.Response(200, json={"title": "2026 FIFA World Cup Group L"})

    r = resolve_wikipedia(SPINE, _fetcher_for(handler))
    assert r.resolved
    assert r.key == "page_title"
    assert r.value == "2026_FIFA_World_Cup_Group_L"


def test_wikipedia_gap_when_page_absent():
    def handler(request):
        return httpx.Response(404, json={"title": "Not found"})

    r = resolve_wikipedia(SPINE, _fetcher_for(handler))
    assert r.value is None
    assert "no verifiable page" in r.reason


def test_wikipedia_knockout_falls_back_to_stage_page():
    ko_spine = {**SPINE, "stage": "QUARTER_FINALS", "group": None}

    def handler(request):
        assert "knockout_stage" in str(request.url)
        return httpx.Response(200, json={})

    r = resolve_wikipedia(ko_spine, _fetcher_for(handler))
    assert r.value == "2026_FIFA_World_Cup_knockout_stage"


def test_guardian_gap_without_key(monkeypatch):
    monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)

    def handler(request):  # must never be called without a key
        raise AssertionError("guardian search hit without an API key")

    r = resolve_guardian(SPINE, _fetcher_for(handler))
    assert r.value is None
    assert "GUARDIAN_API_KEY" in r.reason


def test_guardian_resolves_dated_slug_with_key():
    def handler(request):
        assert "api-key=testkey" in str(request.url)
        return httpx.Response(200, json=GUARDIAN_SEARCH)

    r = resolve_guardian(SPINE, _fetcher_for(handler), api_key="testkey")
    assert r.resolved
    assert r.key == "guardian_path"
    assert r.value == "2026/jun/17/england-v-croatia-world-cup-2026-live-updates"


def test_bbc_scrapes_live_id_from_fixtures_page():
    def handler(request):
        assert "scores-fixtures/2026-06-17" in str(request.url)
        return httpx.Response(200, text=BBC_FIXTURES_HTML)

    r = resolve_bbc(SPINE, _fetcher_for(handler))
    assert r.resolved
    assert r.key == "bbc_live_id"
    assert r.value == "cp36z3qpzrxt"


def test_bbc_falls_back_to_next_day_for_late_kickoff():
    # BBC groups by UK time; a late-UTC match can land on the following day.
    late = {**SPINE, "utc_date": "2026-06-17T23:30:00Z"}

    def handler(request):
        if "scores-fixtures/2026-06-18" in str(request.url):
            return httpx.Response(200, text=BBC_FIXTURES_HTML)
        return httpx.Response(200, text="<ul></ul>")  # nothing on the UTC date

    r = resolve_bbc(late, _fetcher_for(handler))
    assert r.value == "cp36z3qpzrxt"


def test_bbc_gap_when_no_block_matches():
    only_other = (
        '<li data-tipo-topic-id="ckg78g6pnyzt">'
        "<span>Argentina 3 , Algeria 0</span></li>"
    )

    def handler(request):
        return httpx.Response(200, text=only_other)

    r = resolve_bbc(SPINE, _fetcher_for(handler))
    assert r.value is None
    assert "no matching fixture" in r.reason


def test_team_name_matching_tolerates_islands_suffix():
    # spine short name "Cape Verde" vs the scoreboard's "Cape Verde Islands".
    spine = {
        **SPINE,
        "home_team": {"name": "Spain", "short_name": "Spain", "tla": "ESP"},
        "away_team": {
            "name": "Cape Verde Islands",
            "short_name": "Cape Verde",
            "tla": "CPV",
        },
    }
    payload = {
        "events": [
            {
                "id": "760428",
                "competitions": [
                    {
                        "competitors": [
                            {"team": {"displayName": "Spain"}},
                            {"team": {"displayName": "Cape Verde"}},
                        ]
                    }
                ],
            }
        ]
    }

    def handler(request):
        return httpx.Response(200, json=payload)

    r = resolve_espn(spine, _fetcher_for(handler))
    assert r.value == "760428"


def test_orchestrator_runs_default_set_and_never_fabricates(monkeypatch):
    monkeypatch.delenv("GUARDIAN_API_KEY", raising=False)

    # espn + tsdb + bbc resolve; wikipedia 404s -> gap; guardian keyless -> gap.
    def handler(request):
        url = str(request.url)
        if "scoreboard" in url:
            return httpx.Response(200, json=ESPN_SCOREBOARD)
        if "eventsday" in url:
            return httpx.Response(200, json=TSDB_EVENTSDAY)
        if "rest_v1/page/summary" in url:
            return httpx.Response(404, json={})
        if "scores-fixtures" in url:
            return httpx.Response(200, text=BBC_FIXTURES_HTML)
        raise AssertionError(f"unexpected url {url}")

    results = resolve_spine_source_ids(SPINE, fetcher=_fetcher_for(handler))
    by_source = {r.source_id: r for r in results}
    assert set(by_source) == set(DEFAULT_RESOLVERS)
    assert by_source["espn"].value == "760437"
    assert by_source["tsdb"].value == "2391743"
    assert by_source["bbc"].value == "cp36z3qpzrxt"
    assert by_source["wikipedia"].value is None  # honest gap
    assert by_source["guardian"].value is None  # keyless gap
