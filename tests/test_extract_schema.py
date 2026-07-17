"""IncidentDraft strict schema + provider abstraction + `wdp extract` (SPEC §3.7/§6).

Offline (SPEC §10): the provider subprocess call is a fake runner, so the full
prompt -> parse -> schema-validate path runs with no ``claude`` / ``codex`` /
``ollama`` CLI installed. Acceptance (M4 box 1): ``wdp extract --match <fixture>``
produces schema-valid drafts from BOTH CLI providers.
"""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

import wdp.cli as cli
from wdp.extract import (
    ExtractionError,
    SchemaValidationError,
    build_providers,
    is_schema_valid,
    schema_errors,
    validate_draft,
)
from wdp.extract.draft import IncidentDraft
from wdp.extract.providers import ClaudeCodeProvider, CodexCliProvider, OllamaProvider

runner = CliRunner()


def valid_draft(match_id: str = "fd537409") -> dict:
    return {
        "match_id": match_id,
        "type": "var_overturn_penalty_awarded",
        "minute": {"period": 2, "minute": 63, "added": 0},
        "on_field_decision": "no penalty",
        "final_decision": "penalty",
        "overturned": True,
        "participants": [
            {"role": "won_by", "player_name": "A. Player", "team_name": "Team X"}
        ],
        "confidence_notes": "clear VAR overturn",
    }


# --- schema contract ---------------------------------------------------------


def test_valid_draft_passes_schema_and_models():
    data = valid_draft()
    assert is_schema_valid(data)
    assert schema_errors(data) == []
    draft = validate_draft(data)
    assert isinstance(draft, IncidentDraft)
    assert draft.match_id == "fd537409"
    assert draft.to_schema_dict() == data


def test_model_round_trips_through_schema():
    draft = IncidentDraft.model_validate(valid_draft())
    assert is_schema_valid(draft.to_schema_dict())


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("match_id"),  # missing required field
        lambda d: d.update(type="not_a_real_type"),  # enum violation
        lambda d: d.update(extra_field=1),  # additionalProperties: false
        lambda d: d.update(overturned="yes"),  # wrong type (str not bool)
        lambda d: d["minute"].update(period=9),  # period out of range
        lambda d: d["minute"].pop("added"),  # missing nested required
        lambda d: d["participants"][0].pop("role"),  # missing participant field
    ],
)
def test_schema_rejects_invalid_drafts(mutate):
    data = valid_draft()
    mutate(data)
    assert not is_schema_valid(data)
    with pytest.raises(SchemaValidationError):
        validate_draft(data)


# --- providers (offline, fake runner) ----------------------------------------


def _claude_stdout(draft: dict) -> str:
    """`claude -p ... --output-format json` wraps model text in a result envelope."""
    return json.dumps({"type": "result", "result": json.dumps(draft)})


def _codex_stdout(draft: dict) -> str:
    """`codex exec --json` emits JSONL events; the draft rides the final message."""
    lines = [
        json.dumps({"type": "start"}),
        json.dumps({"type": "message", "message": "```json\n" + json.dumps(draft) + "\n```"}),
    ]
    return "\n".join(lines) + "\n"


def _ollama_stdout(draft: dict) -> str:
    return "Here is the incident:\n" + json.dumps(draft) + "\n"


def _match_id_from_prompt(argv) -> str:
    for tok in argv:
        for line in str(tok).splitlines():
            if line.startswith("match_id:"):
                return line.split(":", 1)[1].strip()
    return "fd537409"


def fake_runner(argv):
    """Route by CLI name to the right stdout envelope, echoing the prompt match_id."""
    mid = _match_id_from_prompt(argv)
    draft = valid_draft(mid)
    tool = argv[0]
    if tool == "claude":
        return _claude_stdout(draft)
    if tool == "codex":
        return _codex_stdout(draft)
    if tool == "ollama":
        return _ollama_stdout(draft)
    raise AssertionError(f"unexpected tool {tool}")


@pytest.mark.parametrize(
    "cls",
    [ClaudeCodeProvider, CodexCliProvider, OllamaProvider],
)
def test_each_provider_produces_schema_valid_draft(cls):
    provider = cls(runner=fake_runner)
    draft = provider.extract("fd537409", claims=[], spine=None)
    assert isinstance(draft, IncidentDraft)
    assert is_schema_valid(draft.to_schema_dict())
    assert draft.match_id == "fd537409"


def test_provider_argv_shapes():
    assert ClaudeCodeProvider().argv("P")[:2] == ["claude", "-p"]
    assert "--output-format" in ClaudeCodeProvider().argv("P")
    assert CodexCliProvider().argv("P")[:3] == ["codex", "exec", "--json"]
    assert OllamaProvider().argv("P")[:2] == ["ollama", "run"]


def test_retry_once_then_succeeds():
    calls = {"n": 0}

    def flaky(argv):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({"type": "result", "result": "not json at all"})
        return _claude_stdout(valid_draft())

    draft = ClaudeCodeProvider(runner=flaky).extract("fd537409", claims=[])
    assert calls["n"] == 2  # one retry (SPEC §3.7)
    assert draft.type == "var_overturn_penalty_awarded"


def test_two_failures_raise_extraction_error():
    def always_bad(argv):
        bad = valid_draft()
        bad["type"] = "bogus"  # schema violation every time
        return _claude_stdout(bad)

    with pytest.raises(ExtractionError):
        ClaudeCodeProvider(runner=always_bad).extract("fd537409", claims=[])


def test_build_providers_unknown_name_raises():
    with pytest.raises(ValueError):
        build_providers(["nope"])


# --- `wdp extract --match <fixture>` end-to-end (M4 box 1) --------------------


def test_extract_command_both_cli_providers_schema_valid(tmp_path, monkeypatch):
    monkeypatch.setenv("WDP_EXTRACTORS", "claude-code,codex-cli")
    monkeypatch.setattr(cli, "EXTRACT_DIR", tmp_path / "extract")
    monkeypatch.setattr(cli, "_extract_runner", lambda: fake_runner)

    result = runner.invoke(cli.app, ["extract", "--match", "fd537409"])
    assert result.exit_code == 0, result.output

    out = tmp_path / "extract" / "fd537409.json"
    assert out.is_file()
    payload = json.loads(out.read_text())
    assert payload["extractors"] == ["claude-code", "codex-cli"]
    assert payload["clusters"], "fixture fd537409 should yield clusters"

    for ce in payload["clusters"]:
        # Both CLI providers drafted, and every draft is schema-valid (box 1).
        assert set(ce["drafts"]) == {"claude-code", "codex-cli"}
        for draft in ce["drafts"].values():
            assert is_schema_valid(draft)
            assert draft["match_id"] == "fd537409"
