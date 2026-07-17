"""Full-corpus parse: every archived real match parses without crashing (M2 box 4).

SPEC §8 / PLAN T2.9: the daily full-corpus parse must run every archived match's
raw through all incident parsers with per-match errors "logged, never fatal". This
exercises the same driver over every committed fixture corpus match (including
``fd537385``, which has raw but no golden yet) and asserts none of them raises.
Offline: reads committed ``fixtures/{match}/raw`` only, no network.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.cli import _parse_match_claims

runner = CliRunner()

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

#: Every fixture match that has an archived raw dir (the real-fetched corpus).
CORPUS = sorted(
    p.name for p in FIXTURES.iterdir() if p.is_dir() and (p / "raw").is_dir()
)


def test_corpus_is_non_empty():
    # Guard against the glob silently matching nothing.
    assert CORPUS, "no fixture matches with a raw/ dir found"


@pytest.mark.parametrize("match_id", CORPUS)
def test_every_archived_match_parses_without_raising(match_id):
    raw_dir = FIXTURES / match_id / "raw"
    # Must not raise; a per-source parser error is caught inside and reported.
    per_source, merged = _parse_match_claims(match_id, "2026-07-17T19:20:00Z", raw_dir)
    assert isinstance(per_source, dict)
    assert isinstance(merged, list)


@pytest.mark.parametrize("match_id", CORPUS)
def test_cli_claims_over_corpus_exits_clean(match_id, monkeypatch, tmp_path):
    # `wdp claims --fixtures` over each corpus match exits 0 (never crashes).
    monkeypatch.setattr(cli, "CLAIMS_DIR", tmp_path)
    result = runner.invoke(cli.app, ["claims", "--match", match_id, "--fixtures", "--no-write"])
    assert result.exit_code == 0, result.output


def test_a_bad_source_raw_is_non_fatal(monkeypatch, tmp_path):
    """A single malformed source payload is logged and skipped, not fatal."""
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    # espn parser expects JSON; hand it garbage to force a parser error.
    (raw_dir / "espn.json").write_text("this is not json{", encoding="utf-8")
    (raw_dir / "bbc.html").write_text("<html>no events</html>", encoding="utf-8")

    per_source, merged = _parse_match_claims("fdX", "2026-07-17T19:20:00Z", raw_dir)
    # No crash; espn dropped, run continues.
    assert "espn" not in per_source
    assert isinstance(merged, list)
