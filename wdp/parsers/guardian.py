"""Guardian minute-by-minute parser: archived HTML -> ``[Claim]`` (SPEC §4 guardian, T2.3).

Where the minute-stamped incidents live
---------------------------------------
A Guardian MBM live blog is a DCR (dotcomrendering) page. The full minute-by-minute
stream is paginated (a saved snapshot embeds only page 1 = the most recent posts), but
the page also hydrates the ``FootballMatchHeaderWrapper`` island whose ``props`` carry
the whole ``article`` object — and crucially ``article.keyEvents``: Guardian's own
editorially-curated list of the match's key moments, spanning the *whole* match (both
halves), each a live-blog block with a ``title`` ("GOAL! England 1-0 Croatia (Kane 12
pen)", "Penalty for England!") and the verbatim MBM prose. That curated feed is this
parser's source: it is Guardian's minute-stamped incident record, present in the
archived bytes and re-parseable offline, and it survives pagination (unlike the raw
first-half blocks).

Vocabulary mapping (SPEC §3.3)
------------------------------
Classification is driven off the editorial ``title`` (clean and reliable) with the body
prose as a secondary signal for VAR wording; summary blocks (HALF TIME / FULL TIME /
Teams / Preamble / reaction) match no incident keyword and are skipped. The mapper is
VAR-aware: a title/body carrying "VAR" (or "video assistant review") maps to the
``var_check_*`` / ``var_overturn_*`` / ``var_no_change`` vocabulary that clusters as one
VAR episode (SPEC §5). NOTE: for the fd537409 fixture Guardian's captured text frames
the 12' penalty retake as *encroachment*, not VAR — it contains no "VAR" token — so this
parser honestly emits the episode as ``penalty_awarded`` (9') / ``penalty_missed`` (10',
the retaken miss) / ``penalty_scored`` (12'), not a ``var_*`` claim. The VAR capability
is exercised in the unit tests against VAR-worded text.
"""

from __future__ import annotations

import html as _html
import json
import re

from wdp.claim import Claim, IncidentType, Minute, make_claim_id, sort_claims

SOURCE_ID = "guardian"

#: The DCR island whose ``props`` embed the full ``article`` (incl. keyEvents).
_ISLAND_MARKER = 'name="FootballMatchHeaderWrapper"'
_TEXT_BLOCK = "TextBlockElement"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
#: Leading "12 min:" / "45 min +5:" prefix that Guardian puts on MBM prose entries.
_MIN_PREFIX_RE = re.compile(r"^\s*(\d+)\s*min(?:\s*\+\s*(\d+))?\s*:", re.I)
#: Minute inside a goal-title parenthetical: "(Kane 12 pen)", "(Musa 45+5)".
_PAREN_MIN_RE = re.compile(r"(\d+)(?:\s*\+\s*(\d+))?")
#: "VAR" as a standalone token (not the CSS ``var(...)`` that litters the page).
_VAR_RE = re.compile(r"\bVAR\b")


def extract_article(html: str) -> dict:
    """Decode the ``article`` object from the FootballMatchHeaderWrapper island props.

    The ``props`` attribute value is HTML-entity-escaped JSON (``&quot;`` for every
    inner quote), so the attribute contains no literal ``"`` until its terminator: we
    slice from ``props="`` to the next literal quote, unescape the entities, and
    ``json.loads``.
    """
    i = html.find(_ISLAND_MARKER)
    if i == -1:
        raise ValueError("FootballMatchHeaderWrapper island not found in Guardian HTML")
    p = html.find('props="', i)
    if p == -1:
        raise ValueError("props attribute not found on Guardian match-header island")
    start = p + len('props="')
    end = html.index('"', start)
    obj = json.loads(_html.unescape(html[start:end]))
    article = obj.get("article")
    if not article:
        raise ValueError("article object not found in Guardian island props")
    return article


def _block_text(block: dict) -> str:
    """Concatenate the block's TextBlockElement HTML into clean, tag-free prose."""
    parts = []
    for el in block.get("elements") or []:
        if (el.get("_type") or "").endswith(_TEXT_BLOCK):
            parts.append(_html.unescape(_TAG_RE.sub("", el.get("html") or "")))
    return _WS_RE.sub(" ", " ".join(parts)).strip()


def _minute_raw(title: str, body: str) -> str | None:
    """Extract the source minute string ("12", "45+5") for a key-event block.

    Prefers the "N min[ +M]:" prefix on the MBM prose; falls back to the trailing
    parenthetical of a goal title ("... (Kane 12 pen)" -> "12", "(Musa 45+5)" ->
    "45+5"). Returns ``None`` if neither yields a minute.
    """
    m = _MIN_PREFIX_RE.match(body)
    if m:
        return f"{m.group(1)}+{m.group(2)}" if m.group(2) else m.group(1)
    parens = re.findall(r"\(([^)]*)\)", title)
    if parens:
        pm = _PAREN_MIN_RE.search(parens[-1])
        if pm:
            return f"{pm.group(1)}+{pm.group(2)}" if pm.group(2) else pm.group(1)
    return None


def _var_type(text: str) -> IncidentType:
    """Map VAR-worded text to a specific ``var_*`` incident type (SPEC §3.3).

    An *outcome* verb (rescinded / disallowed / awarded-after-review) yields the
    matching ``var_overturn_*`` or ``var_no_change``; otherwise a bare check yields the
    matching ``var_check_*``. Checked outcome-first so a resolved episode isn't mistaken
    for an open check.
    """
    t = text.lower()
    overturn = "overturn" in t or "overrule" in t
    disallowed = "disallow" in t or "ruled out" in t or "chalk" in t
    if "penalty" in t and ("rescind" in t or "cancel" in t or "no penalty" in t):
        return IncidentType.VAR_OVERTURN_PENALTY_RESCINDED
    if overturn and "penalty" in t:
        return IncidentType.VAR_OVERTURN_PENALTY_AWARDED
    if disallowed:
        return IncidentType.VAR_OVERTURN_GOAL_DISALLOWED
    if overturn and "goal" in t:
        return IncidentType.VAR_OVERTURN_GOAL_ALLOWED
    if overturn and "red" in t:
        return IncidentType.VAR_OVERTURN_RED_ISSUED
    if "no change" in t or "check complete" in t or "decision stands" in t:
        return IncidentType.VAR_NO_CHANGE
    if "penalty" in t:
        return IncidentType.VAR_CHECK_PENALTY
    if "goal" in t:
        return IncidentType.VAR_CHECK_GOAL
    if "red" in t:
        return IncidentType.VAR_CHECK_RED
    return IncidentType.VAR_NO_CHANGE


def classify(title: str, body: str) -> IncidentType | None:
    """Map a key-event block to a SPEC §3.3 incident type, or ``None`` to skip.

    Title-driven (Guardian's key-event titles are editorial and clean); the body prose
    is only consulted for VAR wording. Non-incident blocks (HALF TIME / FULL TIME /
    Teams / Preamble / reaction) match nothing and are dropped.
    """
    t = (title or "").lower()
    combined = f"{title} {body}"
    if _VAR_RE.search(combined) or "video assistant" in combined.lower():
        return _var_type(combined)
    if t.startswith("goal"):
        parens = re.findall(r"\(([^)]*)\)", t)
        if parens and ("pen" in parens[-1]):
            return IncidentType.PENALTY_SCORED
        return IncidentType.GOAL
    if "penalty" in t:
        if "miss" in t or "save" in t or "retake" in t:
            return IncidentType.PENALTY_MISSED
        return IncidentType.PENALTY_AWARDED
    if "red card" in t or "sent off" in t or "straight red" in t or "shown a red" in t:
        return IncidentType.CARD_RED
    if "second yellow" in t or "second booking" in t:
        return IncidentType.CARD_SECOND_YELLOW
    if "yellow" in t or "booked" in t:
        return IncidentType.CARD_YELLOW
    if "offside" in t and ("disallow" in t or "ruled out" in t or "chalk" in t):
        return IncidentType.OFFSIDE_FLAG
    return None


def parse(
    raw: str | bytes,
    match_id: str,
    retrieved_at: str,
    url: str | None = None,
) -> list[Claim]:
    """Parse archived Guardian MBM HTML into ``[Claim]`` (SPEC §3.2).

    Walks ``article.keyEvents``, classifies each to the SPEC §3.3 vocabulary, and
    emits a claim per incident-bearing block. ``retrieved_at`` is recorded but excluded
    from ``claim_id`` (SPEC §2). Claims come back deterministically sorted.
    """
    html = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
    article = extract_article(html)
    if url is None:
        url = article.get("webURL") or article.get("canonicalUrl") or ""

    claims: list[Claim] = []
    for block in article.get("keyEvents") or []:
        title = (block.get("title") or "").strip()
        body = _block_text(block)
        incident_type = classify(title, body)
        if incident_type is None:
            continue
        minute_raw = _minute_raw(title, body)
        if minute_raw is None:
            continue  # incident keyword but no recoverable minute -> not a claim

        raw_text = title or body
        description = body or title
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
    return sort_claims(claims)
