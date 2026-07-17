"""`wdp claims` CLI: parse a match's archived raw into a merged claims.jsonl (SPEC §4, M2 box 1).

Deterministic, offline: reads the committed ``fixtures/{match}/raw`` via ``--fixtures`` and
asserts the merged output reproduces ``fixtures/{match}/golden/claims.jsonl`` byte-for-byte
(``--check``). No network, no writes (``--no-write``).

HONESTY NOTE: the merged ``claims.jsonl`` goldens are AGENT-GENERATED (union of the per-source
parser outputs, cross-checked across sources) and await Thomas's hand-verification — this issue
is ``human``-labelled for that reason.
"""

from pathlib import Path

from typer.testing import CliRunner

import wdp.cli as cli
from wdp.claim import claims_to_jsonl
from wdp.parsers.driver import merge_claims

runner = CliRunner()

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_claims_reproduces_merged_golden_fd537409():
    result = runner.invoke(cli.app, ["claims", "--match", "fd537409", "--fixtures", "--no-write", "--check"])
    assert result.exit_code == 0, result.stdout
    assert "check: OK" in result.stdout
    assert "merged: 41 claim(s) from 5 source(s)" in result.stdout


def test_claims_reproduces_merged_golden_fd537369():
    # Goalless match: only espn + tsdb contribute (bbc/guardian/wikipedia are empty).
    result = runner.invoke(cli.app, ["claims", "--match", "fd537369", "--fixtures", "--no-write", "--check"])
    assert result.exit_code == 0, result.stdout
    assert "check: OK" in result.stdout


def test_claims_merge_equals_union_of_per_source_goldens():
    """The merged golden is exactly the sorted union of the per-source goldens."""
    from wdp.claim import read_claims_jsonl

    for match_id in ("fd537409", "fd537369"):
        golden = (FIXTURES / match_id / "golden" / "claims.jsonl").read_text(encoding="utf-8")
        per_source = {}
        for src in ("bbc", "guardian", "espn", "wikipedia", "tsdb"):
            p = FIXTURES / match_id / "golden" / f"{src}.jsonl"
            if p.is_file() and p.stat().st_size:
                per_source[src] = read_claims_jsonl(p)
        assert claims_to_jsonl(merge_claims(per_source)) == golden


def test_claims_writes_per_source_and_merged(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "CLAIMS_DIR", tmp_path)
    result = runner.invoke(cli.app, ["claims", "--match", "fd537409", "--fixtures"])
    assert result.exit_code == 0, result.stdout
    merged = tmp_path / "fd537409" / "claims.jsonl"
    assert merged.is_file()
    assert (tmp_path / "fd537409" / "wikipedia.jsonl").is_file()
    assert (tmp_path / "fd537409" / "tsdb.jsonl").is_file()
    golden = (FIXTURES / "fd537409" / "golden" / "claims.jsonl").read_text(encoding="utf-8")
    assert merged.read_text(encoding="utf-8") == golden
