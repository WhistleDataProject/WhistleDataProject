"""Source-registry loader: reads rules/sources.yaml, resolves url_patterns.

Offline: exercises the committed rules/sources.yaml only, no network.
"""

import pytest

from wdp.archive.sources import load_sources, resolve_url, url_pattern_for


def test_committed_registry_has_press_sources():
    sources = load_sources()
    for sid in ("bbc", "guardian", "espn"):
        assert sid in sources
        assert sources[sid]["url_pattern"]


def test_resolve_url_fills_placeholders_from_committed_registry():
    assert (
        resolve_url("bbc", bbc_live_id="c0qykky8x8wt")
        == "https://www.bbc.com/sport/football/live/c0qykky8x8wt"
    )
    assert (
        resolve_url("guardian", guardian_path="2026/jul/15/england-v-argentina-world-cup-2026-semi-final-live")
        == "https://www.theguardian.com/football/live/"
        "2026/jul/15/england-v-argentina-world-cup-2026-semi-final-live"
    )
    assert (
        resolve_url("espn", espn_event_id=760515)
        == "https://site.api.espn.com/apis/site/v2/sports/soccer/fifa.world/summary?event=760515"
    )


def test_unknown_source_raises():
    with pytest.raises(KeyError, match="nope"):
        url_pattern_for("nope")


def test_source_without_url_pattern_raises():
    # fifa_pdf carries url_pattern: null (discovered, not templated).
    with pytest.raises(ValueError, match="fifa_pdf"):
        url_pattern_for("fifa_pdf")
