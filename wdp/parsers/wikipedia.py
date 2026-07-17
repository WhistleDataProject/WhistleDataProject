"""Wikipedia match-report parser: archived Parsoid HTML -> ``[Claim]`` (SPEC §4 wikipedia, T2.5).

Where the minute-stamped incidents live
---------------------------------------
The archived pages are *stage* articles ("2026 FIFA World Cup Group L", "... knockout
stage") that carry many matches, each rendered from a ``{{Football box}}`` template. In
the Parsoid HTML each template is an ``mw:Transclusion`` span whose ``data-mw`` attribute
holds the template's parameters as HTML-entity-escaped JSON: ``team1`` / ``team2`` (a
``{{#invoke:flag|fb...|TLA}}`` carrying the three-letter team code), ``score``, and
``goals1`` / ``goals2`` — the home / away scorer lists, each a wikitext bullet list
``*[[Player|Display]] 12&apos; pen., 42&apos;`` naming the scorer and every goal minute.
That scorer summary is Wikipedia's minute-stamped incident record for the match, present
in the archived bytes and re-parseable offline (SPEC §4 "match report section").

Locating the right match (SPEC §2 identity)
-------------------------------------------
A stage article holds every match in the group/bracket, so the parser must pick the one
box that is *this* ``match_id``. It resolves the match's home/away three-letter codes from
the committed spine (``data/spine/{match_id}.json``, the canonical fdorg mapping, SPEC §2)
and selects the football box whose ``team1``/``team2`` TLAs match. ``goals1`` is the home
team's goals, ``goals2`` the away team's.

Scope & honesty (SPEC §4 "tertiary attester")
----------------------------------------------
Wikipedia's football box summarises *goals* (open-play goals, penalties, own goals) — not
cards, substitutions or the VAR narrative — so this parser emits ``goal`` / ``penalty_scored``
claims only, which is the honest extent of what the archived box records. A goalless match
(fd537369 Spain 0-0 Cape Verde) has empty ``goals1``/``goals2`` and yields no claims, a
deliberate false-positive check. Goal minutes cross-check exactly against the independent
BBC / ESPN / Guardian goldens for the same fixture. The parser never fabricates minutes the
box does not spell out.
"""

from __future__ import annotations

import html as _html
import json
import re
from pathlib import Path

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, sort_claims

SOURCE_ID = "wikipedia"

#: The committed canonical spine (SPEC §1/§2) that maps ``match_id`` -> team TLAs.
_SPINE_DIR = Path(__file__).resolve().parents[2] / "data" / "spine"

#: Every ``data-mw='{"parts":...}'`` Parsoid transclusion blob. The attribute is
#: single-quoted and the JSON uses literal double quotes, so ``'`` only appears as the
#: terminator (apostrophes inside string values are HTML-escaped as ``&apos;``).
_DATA_MW_RE = re.compile(r"""data-mw='(\{"parts".*?\})'""", re.S)
#: The three-letter team code inside a ``{{#invoke:flag|fb|ENG}}`` / ``fb-rt|ENG`` param.
_FLAG_TLA_RE = re.compile(r"fb(?:-rt)?\|([A-Za-z]{3})")
#: A ``[[target|Display]]`` or ``[[Name]]`` wikilink at the start of a scorer bullet.
_WIKILINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")
#: ``{{goal|90+5}}`` / ``{{pen|12}}`` minute templates used on some scorer lines.
_GOAL_TPL_RE = re.compile(r"\{\{\s*(goal|pen)\s*\|\s*(\d+(?:\+\d+)?)[^}]*\}\}", re.I)
#: A bare minute token ("12", "45+5") as it appears before an apostrophe in a scorer line.
_MINUTE_RE = re.compile(r"(\d+(?:\+\d+)?)")
#: <title>2026 FIFA World Cup Group L - Wikipedia</title>
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)\s*-\s*Wikipedia\s*</title>", re.I | re.S)


class _Box:
    """One parsed ``{{Football box}}``: team TLAs + home/away scorer wikitext."""

    __slots__ = ("team1", "team2", "goals1", "goals2", "score")

    def __init__(self, team1, team2, goals1, goals2, score):
        self.team1 = team1
        self.team2 = team2
        self.goals1 = goals1
        self.goals2 = goals2
        self.score = score


def _params_from_template(template: dict) -> dict[str, str]:
    """Flatten a football-box template's numbered params into a ``name -> value`` map.

    Each param value is wikitext of the form ``"name=value\\n"`` (e.g. ``"team1=...\\n"``),
    so we split on the first ``=`` and keep the trimmed remainder.
    """
    params: dict[str, str] = {}
    for value in (template.get("params") or {}).values():
        wt = value.get("wt", "")
        if "=" in wt:
            name, _, val = wt.partition("=")
            params[name.strip()] = val.strip()
    return params


def extract_football_boxes(html: str) -> list[_Box]:
    """Extract every ``{{Football box}}`` transclusion from Parsoid stage-article HTML.

    Each football box is an ``mw:Transclusion`` whose ``data-mw`` JSON (entity-escaped)
    carries the template params. Non-football-box transclusions are ignored.
    """
    boxes: list[_Box] = []
    for match in _DATA_MW_RE.finditer(html):
        try:
            obj = json.loads(match.group(1))
        except (ValueError, TypeError):
            continue
        for part in obj.get("parts") or []:
            template = part.get("template") if isinstance(part, dict) else None
            if not template:
                continue
            target = (template.get("target") or {}).get("wt", "")
            if "football box" not in target.lower():
                continue
            params = _params_from_template(template)
            t1 = _FLAG_TLA_RE.search(params.get("team1", ""))
            t2 = _FLAG_TLA_RE.search(params.get("team2", ""))
            boxes.append(
                _Box(
                    team1=t1.group(1).upper() if t1 else None,
                    team2=t2.group(1).upper() if t2 else None,
                    goals1=params.get("goals1", ""),
                    goals2=params.get("goals2", ""),
                    score=params.get("score", ""),
                )
            )
    return boxes


def _load_spine_tlas(match_id: str, spine_dir: Path) -> tuple[str, str] | None:
    """Read ``(home_tla, away_tla)`` for ``match_id`` from the committed spine."""
    path = spine_dir / f"{match_id}.json"
    if not path.is_file():
        return None
    spine = json.loads(path.read_text(encoding="utf-8"))
    home = ((spine.get("home_team") or {}).get("tla") or "").upper()
    away = ((spine.get("away_team") or {}).get("tla") or "").upper()
    return (home, away) if home and away else None


def _select_box(boxes: list[_Box], home_tla: str | None, away_tla: str | None) -> _Box | None:
    """Pick the football box for this match by (home, away) TLA; single-box fallback."""
    if home_tla and away_tla:
        for box in boxes:
            if box.team1 == home_tla and box.team2 == away_tla:
                return box
        return None
    return boxes[0] if len(boxes) == 1 else None


def _article_url(html: str, score: str) -> str:
    """Best-effort canonical article URL, with the match section anchor when present.

    Prefers the ``{{score link|<page> #<section>|4–2}}`` anchor embedded in the box; falls
    back to the page ``<title>``. Spaces become underscores (Wikipedia's anchor form).
    """
    anchor = ""
    link = re.search(r"score link\|([^|]+)\|", score)
    if link:
        anchor = link.group(1).strip()
    if not anchor:
        title = _TITLE_RE.search(html)
        anchor = title.group(1).strip() if title else ""
    if not anchor:
        return ""
    return "https://en.wikipedia.org/wiki/" + anchor.replace(" ", "_")


def _scorer_display(line: str) -> str | None:
    """The scorer's display name from the leading ``[[target|Display]]`` wikilink."""
    m = _WIKILINK_RE.search(line)
    if not m:
        return None
    return (m.group(2) or m.group(1)).strip()


def _goals_from_line(line: str) -> list[tuple[str, IncidentType]]:
    """Parse one scorer bullet into ``[(minute_raw, incident_type), ...]``.

    Handles both plain wikitext (``12&apos; pen., 42&apos;`` -> "12" penalty + "42" goal)
    and the ``{{goal|N}}`` / ``{{pen|N}}`` minute templates. A ``pen`` marker (or ``{{pen}}``)
    on a minute makes it ``penalty_scored``; everything else (incl. own goals) is a ``goal``.
    """
    goals: list[tuple[str, IncidentType]] = []
    remainder = _WIKILINK_RE.sub("", line, count=1)

    # 1) {{goal|N}} / {{pen|N}} templates, then strip them so plain parsing is clean.
    for tpl, minute in _GOAL_TPL_RE.findall(remainder):
        itype = IncidentType.PENALTY_SCORED if tpl.lower() == "pen" else IncidentType.GOAL
        goals.append((minute, itype))
    remainder = _GOAL_TPL_RE.sub("", remainder)

    # 2) Plain "12' pen., 42'" — comma-split so each qualifier binds to its own minute.
    for chunk in remainder.split(","):
        m = _MINUTE_RE.search(chunk)
        if not m:
            continue
        penalty = bool(re.search(r"pen", chunk, re.I))
        goals.append((m.group(1), IncidentType.PENALTY_SCORED if penalty else IncidentType.GOAL))
    return goals


def _claims_for_side(
    goals_wt: str,
    team_label: str,
    *,
    match_id: str,
    retrieved_at: str,
    url: str,
) -> list[Claim]:
    """Build claims for one team's ``goalsN`` scorer list."""
    claims: list[Claim] = []
    text = _html.unescape(goals_wt or "")
    for line in text.splitlines():
        line = line.strip()
        if not line.lstrip("*").strip():
            continue
        display = _scorer_display(line)
        if not display:
            continue
        for minute_raw, incident_type in _goals_from_line(line):
            pen = incident_type is IncidentType.PENALTY_SCORED
            raw_text = f"{display} {minute_raw}'" + (" pen." if pen else "")
            description = f"{team_label}: {display} {minute_raw}'" + (" (pen.)" if pen else "")
            claim_id = make_claim_id(SOURCE_ID, match_id, minute_raw, incident_type, raw_text)
            claims.append(
                Claim(
                    claim_id=claim_id,
                    source_id=SOURCE_ID,
                    url=url,
                    archived_url=None,
                    archive_status="pending",
                    retrieved_at=retrieved_at,
                    match_id=match_id,
                    minute=Minute.parse(minute_raw),
                    incident_type=incident_type,
                    description=description,
                    raw_text=raw_text,
                    entities=None,
                )
            )
    return claims


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    home_tla: str | None = None,
    away_tla: str | None = None,
    url: str | None = None,
    spine_dir: str | Path | None = None,
) -> list[Claim]:
    """Parse an archived Wikipedia stage article into ``[Claim]`` (SPEC §3.2).

    Extracts every ``{{Football box}}``, selects this match's box by home/away TLA
    (resolved from the committed spine when not passed explicitly, SPEC §2), and emits a
    ``goal`` / ``penalty_scored`` claim per goal minute in ``goals1``/``goals2``.
    ``retrieved_at`` is recorded but excluded from ``claim_id`` (SPEC §2). Claims come back
    deterministically sorted. Returns ``[]`` for a goalless match or when the box cannot be
    located (never guesses a wrong match's goals).
    """
    html = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    if home_tla is None or away_tla is None:
        resolved = _load_spine_tlas(match_id, Path(spine_dir) if spine_dir else _SPINE_DIR)
        if resolved is not None:
            home_tla, away_tla = home_tla or resolved[0], away_tla or resolved[1]

    boxes = extract_football_boxes(html)
    box = _select_box(boxes, home_tla, away_tla)
    if box is None:
        return []

    claim_url = url if url is not None else _article_url(html, box.score)
    home_label = home_tla or box.team1 or "home"
    away_label = away_tla or box.team2 or "away"
    claims = _claims_for_side(
        box.goals1, home_label, match_id=match_id, retrieved_at=retrieved_at, url=claim_url
    )
    claims += _claims_for_side(
        box.goals2, away_label, match_id=match_id, retrieved_at=retrieved_at, url=claim_url
    )
    return sort_claims(claims)
