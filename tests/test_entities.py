"""Entity resolution (SPEC §2): variants, the never-guess contract, aliases.yaml
round-trip, deterministic id minting, and the lineup-normalization code path.

Deterministic and offline. The committed data/aliases.yaml (seeded from the real
spine) is used read-only; writeback tests target tmp_path copies.
"""

import json
from pathlib import Path

import pytest

from wdp.archive.apifootball import extract_lineups, extract_substitutions
from wdp.archive.fdorg import (
    Minute,
    build_spine,
    merge_apifootball_lineups,
    minute_from_elapsed,
    spine_players_from_apifootball,
)
from wdp.entities import (
    EntityResolver,
    Unresolved,
    mint_from_spine,
    normalize_name,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ALIASES = REPO_ROOT / "data" / "aliases.yaml"
SPINE = REPO_ROOT / "data" / "spine" / "fd537388.json"


# --- normalization ------------------------------------------------------------


def test_normalize_folds_accents_case_whitespace_and_initials():
    assert normalize_name("Kylian Mbappé") == "kylian mbappe"
    assert normalize_name("  ENGLAND  ") == "england"
    assert normalize_name("L. Messi") == "l messi"
    assert normalize_name("Trent Alexander-Arnold") == "trent alexander arnold"
    assert normalize_name("O'Shea") == "o shea"
    assert normalize_name(None) == ""
    assert normalize_name("   ") == ""


# --- variant resolution -------------------------------------------------------


def _player_registry() -> EntityResolver:
    data = {
        "teams": {},
        "players": {
            "p1": {
                "name": "Lionel Messi",
                "fd_id": 1,
                "variants": ["Lionel Messi", "L. Messi", "Messi"],
            },
            "p2": {
                "name": "Kylian Mbappé",
                "fd_id": 2,
                "variants": ["Kylian Mbappé", "K. Mbappe", "Mbappe"],
            },
        },
        "referees": {},
    }
    return EntityResolver(data=data)


def test_resolves_variants_accents_initials_and_case():
    r = _player_registry()
    assert r.resolve_player("Lionel Messi") == "p1"
    assert r.resolve_player("L. Messi") == "p1"
    assert r.resolve_player("messi") == "p1"
    # accent-insensitive: stored "Mbappé", queried without the accent
    assert r.resolve_player("Kylian Mbappe") == "p2"
    assert r.resolve_player("K. MBAPPE") == "p2"


def test_committed_aliases_resolve_teams_and_referee():
    r = EntityResolver.load(ALIASES)
    assert r.resolve_team("ENG") == "t2"
    assert r.resolve_team("  england ") == "t2"
    assert r.resolve_team("ARG") == "t1"
    assert r.resolve_team("Argentina") == "t1"
    assert r.resolve_referee("Ismail Elfath") == "r1"
    assert r.canonical_name("t2") == "England"


def test_kind_scoping_and_singular_aliases():
    r = EntityResolver.load(ALIASES)
    # A team name must not resolve when we ask for a referee.
    assert isinstance(r.resolve("England", "referees"), Unresolved)
    assert r.resolve("England", "team") == "t2"  # singular alias accepted
    with pytest.raises(ValueError):
        r.resolve("England", "bogus_kind")


# --- never-guess contract -----------------------------------------------------


def test_unknown_name_is_explicit_unresolved_not_a_guess():
    r = _player_registry()
    result = r.resolve_player("Cristiano Ronaldo")
    assert isinstance(result, Unresolved)
    assert result.reason == "no_match"
    assert not result  # falsy sentinel
    assert result.name == "Cristiano Ronaldo"
    # miss is recorded and inspectable
    assert "Cristiano Ronaldo" in r.unresolved_names()


def test_near_miss_does_not_fuzzy_match():
    r = _player_registry()
    # "Mess-i" / "Lionel Andrés Messi" are NOT listed variants -> must not guess.
    assert isinstance(r.resolve_player("Lionel Andrés Messi"), Unresolved)
    assert isinstance(r.resolve_player("Mess"), Unresolved)


def test_ambiguous_name_returns_unresolved_ambiguous():
    data = {
        "teams": {
            "t1": {"name": "Manchester United", "variants": ["Man United", "United"]},
            "t2": {"name": "Leeds United", "variants": ["Leeds", "United"]},
        },
        "players": {},
        "referees": {},
    }
    r = EntityResolver(data=data)
    res = r.resolve_team("united")
    assert isinstance(res, Unresolved)
    assert res.reason == "ambiguous"
    # unambiguous variants still resolve
    assert r.resolve_team("Man United") == "t1"
    assert r.resolve_team("Leeds") == "t2"


# --- aliases.yaml round-trip (review-UI inline alias fix, SPEC §7) ------------


def test_add_variant_roundtrip(tmp_path):
    src = tmp_path / "aliases.yaml"
    src.write_text(ALIASES.read_text())
    r = EntityResolver.load(src)
    assert isinstance(r.resolve_team("Inglaterra"), Unresolved)

    r.add_variant("t2", "Inglaterra")  # binds + saves

    # In-memory immediately resolves...
    assert r.resolve_team("Inglaterra") == "t2"
    # ...and it persisted: a fresh load resolves too.
    reloaded = EntityResolver.load(src)
    assert reloaded.resolve_team("Inglaterra") == "t2"
    assert reloaded.resolve_team("ENG") == "t2"  # existing variants intact
    # Header/E6 note survives the deterministic writeback.
    assert "PAYWALL-BLOCKED" in src.read_text()


def test_add_variant_is_idempotent(tmp_path):
    src = tmp_path / "aliases.yaml"
    src.write_text(ALIASES.read_text())
    r = EntityResolver.load(src)
    r.add_variant("t2", "ENG", save=False)  # already a variant
    assert r.data["teams"]["t2"]["variants"].count("ENG") == 1


def test_add_variant_rejects_conflict_and_unknown_id(tmp_path):
    src = tmp_path / "aliases.yaml"
    src.write_text(ALIASES.read_text())
    r = EntityResolver.load(src)
    # "England" already resolves to t2 -> refuse to rebind onto t1.
    with pytest.raises(ValueError, match="already resolves"):
        r.add_variant("t1", "England", save=False)
    with pytest.raises(KeyError):
        r.add_variant("t999", "Nowhere", save=False)


# --- deterministic minting ----------------------------------------------------


def _spine_with_lineup() -> dict:
    return {
        "home_team": {
            "fd_id": 770,
            "name": "England",
            "tla": "ENG",
            "lineup": [
                {"fd_id": 2, "name": "H. Kane"},
                {"fd_id": 1, "name": "J. Pickford"},
            ],
            "bench": [{"fd_id": 3, "name": "P. Foden"}],
        },
        "away_team": {"fd_id": 762, "name": "Argentina", "tla": "ARG"},
        "referees": [{"fd_id": 76608, "name": "Ismail Elfath"}],
    }


def test_mint_from_spine_deterministic_ids_and_ordering():
    reg = mint_from_spine(_spine_with_lineup())
    # Teams by fd_id ascending: Argentina (762) -> t1, England (770) -> t2.
    assert reg["teams"]["t1"]["name"] == "Argentina"
    assert reg["teams"]["t2"]["name"] == "England"
    assert reg["teams"]["t2"]["variants"] == ["England", "ENG"]
    # Players: team order (Argentina has none), then England lineup+bench by fd_id.
    assert reg["players"]["p1"]["name"] == "J. Pickford"  # fd_id 1
    assert reg["players"]["p2"]["name"] == "H. Kane"  # fd_id 2
    assert reg["players"]["p3"]["name"] == "P. Foden"  # bench, fd_id 3
    assert reg["referees"]["r1"]["name"] == "Ismail Elfath"


def test_mint_is_idempotent_and_append_only():
    reg = mint_from_spine(_spine_with_lineup())
    before = json.dumps(reg, sort_keys=True)
    mint_from_spine(_spine_with_lineup(), reg)  # re-mint same spine
    assert json.dumps(reg, sort_keys=True) == before  # no new ids, no renumber

    # Extend with a brand-new team -> next integer in the namespace.
    mint_from_spine({"home_team": {"fd_id": 999, "name": "France", "tla": "FRA"}}, reg)
    assert reg["teams"]["t3"]["name"] == "France"
    assert reg["teams"]["t1"]["name"] == "Argentina"  # existing ids untouched


def test_mint_from_committed_spine_matches_committed_aliases():
    spine = json.loads(SPINE.read_text())
    reg = mint_from_spine(spine)
    r = EntityResolver(data=reg)
    # The real spine has empty lineups (free tier) -> no players minted.
    assert reg["players"] == {}
    assert r.resolve_team("ENG") == "t2"
    assert r.resolve_referee("Ismail Elfath") == "r1"


# --- lineup / substitution-minute normalization path --------------------------


def test_minute_from_elapsed_maps_periods():
    assert minute_from_elapsed(23) == Minute(period=1, minute=23, added=0)
    assert minute_from_elapsed(63) == Minute(period=2, minute=63, added=0)
    assert minute_from_elapsed(90, 3) == Minute(period=2, minute=90, added=3)
    assert minute_from_elapsed(105).period == 3
    assert minute_from_elapsed(118).period == 4


# Paid-tier / apifootball-2022-shaped payload (see E6_FINDING.md, test_apifootball.py).
LINEUPS_RESPONSE = {
    "response": [
        {
            "team": {"id": 768, "name": "England"},
            "formation": "4-3-3",
            "coach": {"id": 1, "name": "T. Tuchel"},
            "startXI": [
                {"player": {"id": 1, "name": "J. Pickford", "number": 1, "pos": "G"}},
                {"player": {"id": 9, "name": "H. Kane", "number": 9, "pos": "F"}},
            ],
            "substitutes": [
                {"player": {"id": 11, "name": "P. Foden", "number": 11, "pos": "F"}}
            ],
        },
        {
            "team": {"id": 26, "name": "Argentina"},
            "formation": "4-4-2",
            "coach": {"id": 2, "name": "L. Scaloni"},
            "startXI": [
                # accented name; the sub event below references it WITHOUT accents.
                {"player": {"id": 21, "name": "Ángel Di María", "number": 11, "pos": "M"}},
            ],
            "substitutes": [
                {"player": {"id": 22, "name": "L. Martínez", "number": 22, "pos": "F"}}
            ],
        },
    ]
}

EVENTS_RESPONSE = {
    "response": [
        {"time": {"elapsed": 23, "extra": None}, "type": "Goal",
         "team": {"name": "England"}, "player": {"name": "H. Kane"}},
        {"time": {"elapsed": 70, "extra": None}, "type": "subst",
         "team": {"name": "England"}, "player": {"name": "P. Foden"},
         "assist": {"name": "H. Kane"}},
        {"time": {"elapsed": 90, "extra": 2}, "type": "subst",
         "team": {"name": "Argentina"}, "player": {"name": "L. Martínez"},
         "assist": {"name": "Angel Di Maria"}},  # accents dropped on purpose
    ]
}

# Free-tier spine (no lineups) to be enriched via the apifootball fallback path.
FREE_TIER_MATCH = {
    "id": 537388,
    "utcDate": "2026-07-15T19:00:00Z",
    "status": "FINISHED",
    "competition": {"code": "WC", "name": "FIFA World Cup"},
    "season": {"id": 2398},
    "homeTeam": {"id": 770, "name": "England", "shortName": "England", "tla": "ENG"},
    "awayTeam": {"id": 762, "name": "Argentina", "shortName": "Argentina", "tla": "ARG"},
    "referees": [{"id": 76608, "name": "Ismail Elfath", "type": "REFEREE"}],
}


def test_spine_players_from_apifootball_stamps_sub_minutes():
    team_lineups = extract_lineups(LINEUPS_RESPONSE["response"])
    subs = extract_substitutions(EVENTS_RESPONSE["response"])
    england = next(t for t in team_lineups if t.name == "England")
    start_xi, bench = spine_players_from_apifootball(england, subs)

    kane = next(p for p in start_xi if p.name == "H. Kane")
    assert kane.starter is True
    assert kane.off_minute == Minute(period=2, minute=70, added=0)  # subbed off
    pickford = next(p for p in start_xi if p.name == "J. Pickford")
    assert pickford.off_minute is None  # played the whole match

    foden = next(p for p in bench if p.name == "P. Foden")
    assert foden.starter is False
    assert foden.on_minute == Minute(period=2, minute=70, added=0)  # came on


def test_merge_apifootball_lineups_into_free_tier_spine():
    spine = build_spine(FREE_TIER_MATCH, fetched_at="2026-07-17T00:00:00Z")
    assert spine.lineups_available is False  # free tier: empty
    assert spine.home_team.lineup == []

    team_lineups = extract_lineups(LINEUPS_RESPONSE["response"])
    subs = extract_substitutions(EVENTS_RESPONSE["response"])
    merge_apifootball_lineups(spine, team_lineups, subs)

    assert spine.lineups_available is True
    assert spine.home_team.formation == "4-3-3"
    assert [p.name for p in spine.home_team.lineup] == ["J. Pickford", "H. Kane"]

    # Accent-insensitive sub matching: event said "Angel Di Maria", lineup has
    # "Ángel Di María" -> off_minute still stamped (90+2), never a wrong guess.
    dimaria = spine.away_team.lineup[0]
    assert dimaria.name == "Ángel Di María"
    assert dimaria.off_minute == Minute(period=2, minute=90, added=2)
    martinez = spine.away_team.bench[0]
    assert martinez.on_minute == Minute(period=2, minute=90, added=2)

    # The enriched spine round-trips through JSON (proves the spine JSON CAN carry
    # per-player lineups with substitution minutes).
    dumped = json.loads(json.dumps(spine.model_dump()))
    assert dumped["away_team"]["lineup"][0]["off_minute"] == {
        "period": 2, "minute": 90, "added": 2,
    }


def test_mint_players_from_enriched_spine():
    # After enrichment, mint_from_spine can seed player ids (paywalled for 2026,
    # but the code path is exercised on the paid-shaped payload).
    spine = build_spine(FREE_TIER_MATCH)
    team_lineups = extract_lineups(LINEUPS_RESPONSE["response"])
    subs = extract_substitutions(EVENTS_RESPONSE["response"])
    merge_apifootball_lineups(spine, team_lineups, subs)

    reg = mint_from_spine(spine.model_dump())
    r = EntityResolver(data=reg)
    assert r.resolve_player("H. Kane") in reg["players"]
    assert r.resolve_player("Ángel Di María") in reg["players"]
    # accent-insensitive resolution of a minted player
    assert r.resolve_player("Angel Di Maria") == r.resolve_player("Ángel Di María")
