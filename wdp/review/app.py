"""Review UI FastAPI app — queue + draft editor + decisions (SPEC §7, M4 parts 1-2/3).

Single process, localhost (SPEC §7; PLAN decision 4: FastAPI + HTMX). ``wdp
review`` starts it.

- Part 1 (T4.4): QUEUE VIEW — candidate clusters ordered Tier C first, each with
  its claims' quotes, source badges, archive links.
- Part 2 (T4.5): DRAFT EDITOR — per cluster, type / minute / participants (fed by
  spine lineups) with approve / reject / dispute actions writing
  ``data/decisions/{match_id}.yaml`` (SPEC §3.5). The alias-fix + PDF viewer +
  keyboard flow (T4.6) land in part 3.

Data comes through the minimal DuckDB loader (:mod:`wdp.review.db`, PLAN A6); the
match is (re)loaded per request so writes reflect immediately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from wdp.claim import IncidentType
from wdp.review.data import ReviewMatch, cluster_defaults, load_review_match
from wdp.review.db import build_db, queue_rows
from wdp.review.decisions import (
    VALID_ACTIONS,
    Decision,
    DecisionMinute,
    DecisionOverrides,
    DecisionParticipant,
    read_decisions,
    save_decision,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
DEFAULT_DECISIONS_DIR = Path(__file__).resolve().parents[2] / "data" / "decisions"

#: Human-readable source-trust label for the badge (rules/sources.yaml base_trust).
TRUST_LABEL = {1: "authority", 2: "press", 3: "crowd"}
INCIDENT_TYPES = [t.value for t in IncidentType]


def create_app(
    match_id: str,
    *,
    loader: Callable[[str], ReviewMatch] = load_review_match,
    decisions_dir: Path = DEFAULT_DECISIONS_DIR,
) -> FastAPI:
    """Build the review app for ``match_id``.

    ``loader`` and ``decisions_dir`` are seams so tests drive the app offline and
    write decisions under a tmp path.
    """
    app = FastAPI(title="wdp review", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["trust_label"] = lambda t: TRUST_LABEL.get(t, "unknown")

    def _decisions_by_key(mid: str) -> dict[str, Decision]:
        return {d.cluster_key: d for d in read_decisions(mid, decisions_dir)}

    @app.get("/", response_class=HTMLResponse)
    def queue(request: Request) -> HTMLResponse:
        review = loader(match_id)
        con = build_db(review)
        try:
            clusters = queue_rows(con)
        finally:
            con.close()
        decisions = _decisions_by_key(match_id)
        tier_counts = {"A": 0, "B": 0, "C": 0}
        for rc in clusters:
            tier_counts[rc.tier] = tier_counts.get(rc.tier, 0) + 1
        return templates.TemplateResponse(
            request,
            "queue.html",
            {
                "match": review,
                "clusters": clusters,
                "tier_counts": tier_counts,
                "decisions": decisions,
            },
        )

    @app.get("/cluster/{cluster_key}/editor", response_class=HTMLResponse)
    def editor(request: Request, cluster_key: str) -> HTMLResponse:
        review = loader(match_id)
        rc = review.cluster(cluster_key)
        if rc is None:
            return HTMLResponse("unknown cluster", status_code=404)
        decision = _decisions_by_key(match_id).get(cluster_key)
        return templates.TemplateResponse(
            request,
            "_editor.html",
            {
                "match": review,
                "c": rc,
                "defaults": cluster_defaults(rc),
                "incident_types": INCIDENT_TYPES,
                "decision": decision,
            },
        )

    @app.post("/cluster/{cluster_key}/decide", response_class=HTMLResponse)
    async def decide(request: Request, cluster_key: str) -> HTMLResponse:
        review = loader(match_id)
        rc = review.cluster(cluster_key)
        if rc is None:
            return HTMLResponse("unknown cluster", status_code=404)
        form = await request.form()
        action = str(form.get("action", "")).strip()
        if action not in VALID_ACTIONS:
            return HTMLResponse(f"bad action {action!r}", status_code=400)

        overrides = _parse_overrides(form)
        citation_roles = _parse_citation_roles(form, rc)
        decision = Decision(
            cluster_key=cluster_key,
            action=action,  # type: ignore[arg-type]
            overrides=overrides,
            citation_roles=citation_roles,
            note=str(form.get("note", "")).strip(),
        )
        stored, _ = save_decision(decision, match_id, decisions_dir)
        return templates.TemplateResponse(
            request,
            "_decidezone.html",
            {"c": rc, "decision": stored, "oob": True},
        )

    @app.get("/healthz", response_class=HTMLResponse)
    def healthz() -> HTMLResponse:  # trivial liveness for `wdp review`
        return HTMLResponse("ok")

    return app


def _parse_overrides(form) -> DecisionOverrides:
    """Build DecisionOverrides from the editor form (SPEC §3.5 overrides)."""
    type_ = str(form.get("type", "")).strip() or None

    minute = None
    period_raw = form.get("period")
    minute_raw = form.get("minute")
    if period_raw not in (None, "") and minute_raw not in (None, ""):
        minute = DecisionMinute(
            period=int(period_raw),
            minute=int(minute_raw),
            added=int(form.get("added") or 0),
        )

    participants: list[DecisionParticipant] = []
    # Indexed participant rows: p_role_{i} / p_player_{i} / p_team_{i}.
    indices = sorted(
        {
            int(k.split("_")[-1])
            for k in form.keys()
            if k.startswith("p_role_") and k.split("_")[-1].isdigit()
        }
    )
    for i in indices:
        role = str(form.get(f"p_role_{i}", "")).strip()
        if not role:
            continue
        participants.append(
            DecisionParticipant(
                role=role,
                player_name=str(form.get(f"p_player_{i}", "")).strip(),
                team_name=str(form.get(f"p_team_{i}", "")).strip(),
            )
        )

    return DecisionOverrides(
        type=type_,
        minute=minute,
        participants=participants or None,
    )


def _parse_citation_roles(form, rc) -> dict[str, str]:
    """Per-claim citation role from ``cite_{claim_id}`` selects (SPEC §3.5)."""
    roles: dict[str, str] = {}
    for claim in rc.claims:
        val = str(form.get(f"cite_{claim.claim_id}", "")).strip()
        if val in ("primary", "secondary"):
            roles[claim.claim_id] = val
    return roles
