"""Extraction provider abstraction (SPEC §6).

Interface: ``extract(claims_in_cluster, spine_context) -> IncidentDraft``.

Providers wrap a headless LLM CLI and share one deterministic prompt
(:mod:`wdp.extract.prompt`). Each defines how to spawn its tool (``argv``) and how
to pull the draft JSON out of that tool's stdout envelope (``_parse``); the base
class owns the prompt build, the schema gate, and the SPEC §3.7 retry ("schema
violation = extraction failure, retried once, then Tier B").

Providers (SPEC §6):
- ``claude-code``: ``claude -p "<prompt>" --output-format json`` (JSON envelope).
- ``codex-cli``: ``codex exec --json "<prompt>"`` (JSONL event stream). CLI flags
  are verified at build time; the parser is tolerant of the exact event shape.
- ``ollama``: ``ollama run <model> "<prompt>"`` — strict-zero local fallback.

Config: ``WDP_EXTRACTORS=claude-code,codex-cli`` (SPEC §6/§9) selects which run.

The subprocess call is injected as a ``runner`` callable so tests exercise the full
prompt→parse→validate path offline with no CLI installed.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Callable, Sequence

from wdp.claim import Claim, IncidentType
from wdp.extract.draft import (
    IncidentDraft,
    SchemaValidationError,
    validate_draft,
)
from wdp.extract.prompt import build_prompt

#: argv -> stdout. The default shells out; tests inject a fake.
Runner = Callable[[Sequence[str]], str]

#: Default extractor set (SPEC §6): the two headless CLI providers.
DEFAULT_EXTRACTORS = ("claude-code", "codex-cli")

#: Allowed draft ``type`` values (SPEC §3.1), shared with the prompt.
ALLOWED_TYPES = tuple(t.value for t in IncidentType)


class ExtractionError(RuntimeError):
    """A provider failed to produce a schema-valid draft (SPEC §3.7 ⇒ Tier B)."""


def _subprocess_runner(argv: Sequence[str]) -> str:
    """Default runner: run ``argv`` and return stdout (raises on non-zero exit)."""
    proc = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _first_json_object(text: str) -> dict:
    """Extract the first balanced ``{...}`` JSON object from arbitrary text.

    Tolerant of markdown fences / preamble a chatty CLI may emit around the object.
    """
    start = text.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    chunk = text[start : i + 1]
                    try:
                        return json.loads(chunk)
                    except json.JSONDecodeError:
                        break  # not valid JSON; advance to next '{'
        start = text.find("{", start + 1)
    raise ExtractionError("no JSON object found in provider output")


class Provider:
    """Base extraction provider (SPEC §6). Subclasses define ``argv`` + ``_parse``."""

    name: str = "base"

    def __init__(self, *, runner: Runner | None = None, model: str | None = None):
        self._runner = runner or _subprocess_runner
        self.model = model

    def argv(self, prompt: str) -> list[str]:  # pragma: no cover - abstract
        raise NotImplementedError

    def _parse(self, raw: str) -> dict:  # pragma: no cover - abstract
        """Pull the draft JSON dict out of this CLI's stdout envelope."""
        raise NotImplementedError

    def _run_once(self, prompt: str) -> IncidentDraft:
        raw = self._runner(self.argv(prompt))
        return validate_draft(self._parse(raw))

    def extract(
        self,
        match_id: str,
        claims: Sequence[Claim],
        spine: dict | None = None,
    ) -> IncidentDraft:
        """Extract one IncidentDraft from a cluster's claims (SPEC §6).

        Retries ONCE on any schema/parse failure, then raises
        :class:`ExtractionError` (the SPEC §3.7 "retried once, then Tier B" gate).
        """
        prompt = build_prompt(match_id, claims, spine, allowed_types=ALLOWED_TYPES)
        last_exc: Exception | None = None
        for _ in range(2):  # initial attempt + one retry (SPEC §3.7)
            try:
                return self._run_once(prompt)
            except (SchemaValidationError, ExtractionError, json.JSONDecodeError) as exc:
                last_exc = exc
            except subprocess.CalledProcessError as exc:
                last_exc = ExtractionError(f"{self.name} CLI failed: {exc}")
        raise ExtractionError(
            f"{self.name}: no schema-valid draft after retry ({last_exc})"
        ) from last_exc


class ClaudeCodeProvider(Provider):
    """``claude -p "<prompt>" --output-format json`` (SPEC §6)."""

    name = "claude-code"

    def argv(self, prompt: str) -> list[str]:
        argv = ["claude", "-p", prompt, "--output-format", "json"]
        if self.model:
            argv += ["--model", self.model]
        return argv

    def _parse(self, raw: str) -> dict:
        # --output-format json wraps the model text in a result envelope; the
        # draft JSON is the ``result`` string. Fall back to scanning raw stdout.
        try:
            env = json.loads(raw)
        except json.JSONDecodeError:
            return _first_json_object(raw)
        if isinstance(env, dict) and "result" in env:
            result = env["result"]
            if isinstance(result, dict):
                return result
            if isinstance(result, str):
                return _first_json_object(result)
        if isinstance(env, dict) and env.get("type") != "result":
            return _first_json_object(raw)
        return env if isinstance(env, dict) else _first_json_object(raw)


class CodexCliProvider(Provider):
    """``codex exec --json "<prompt>"`` (SPEC §6; JSONL event stream)."""

    name = "codex-cli"

    def argv(self, prompt: str) -> list[str]:
        argv = ["codex", "exec", "--json", prompt]
        if self.model:
            argv += ["--model", self.model]
        return argv

    def _parse(self, raw: str) -> dict:
        # --json emits one JSON event per line; the draft is in the last event
        # carrying assistant/agent message text. Collect candidate texts, newest
        # first, and take the first that yields a JSON object.
        texts: list[str] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            for key in ("message", "content", "text", "delta", "result"):
                val = event.get(key) if isinstance(event, dict) else None
                if isinstance(val, str) and val.strip():
                    texts.append(val)
        for text in reversed(texts):
            try:
                return _first_json_object(text)
            except ExtractionError:
                continue
        return _first_json_object(raw)  # fallback: whole stdout


class OllamaProvider(Provider):
    """``ollama run <model> "<prompt>"`` — strict-zero local fallback (SPEC §6)."""

    name = "ollama"

    def __init__(self, *, runner: Runner | None = None, model: str | None = None):
        super().__init__(runner=runner, model=model or "llama3.1")

    def argv(self, prompt: str) -> list[str]:
        return ["ollama", "run", self.model, prompt]

    def _parse(self, raw: str) -> dict:
        return _first_json_object(raw)


PROVIDERS: dict[str, type[Provider]] = {
    ClaudeCodeProvider.name: ClaudeCodeProvider,
    CodexCliProvider.name: CodexCliProvider,
    OllamaProvider.name: OllamaProvider,
}


def parse_extractors(value: str | None) -> list[str]:
    """Parse a ``WDP_EXTRACTORS`` value into a de-duplicated provider-name list."""
    if not value:
        return list(DEFAULT_EXTRACTORS)
    names: list[str] = []
    for part in value.split(","):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return names or list(DEFAULT_EXTRACTORS)


def get_extractor_names(env: dict | None = None) -> list[str]:
    """Resolve the configured extractor names (``WDP_EXTRACTORS``, SPEC §6/§9)."""
    source = env if env is not None else os.environ
    return parse_extractors(source.get("WDP_EXTRACTORS"))


def build_providers(
    names: Sequence[str], *, runner: Runner | None = None
) -> list[Provider]:
    """Instantiate providers by name (unknown names raise)."""
    built: list[Provider] = []
    for name in names:
        cls = PROVIDERS.get(name)
        if cls is None:
            raise ValueError(
                f"unknown extractor {name!r}; known: {sorted(PROVIDERS)}"
            )
        built.append(cls(runner=runner))
    return built
