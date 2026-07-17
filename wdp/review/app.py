"""Review UI FastAPI app — queue + editor + decisions + alias-fix + PDF (SPEC §7, M4).

Single process, localhost (SPEC §7; PLAN decision 4: FastAPI + HTMX). ``wdp
review`` starts it.

- Part 1 (T4.4): QUEUE VIEW — candidate clusters ordered Tier C first, each with
  its claims' quotes, source badges, archive links.
- Part 2 (T4.5): DRAFT EDITOR — per cluster, type / minute / participants (fed by
  spine lineups) with approve / reject / dispute actions writing
  ``data/decisions/{match_id}.yaml`` (SPEC §3.5).
- Part 3 (T4.6): INLINE ALIAS FIX (binds a name string to a canonical id, writes
  ``data/aliases.yaml``, re-resolution reflects immediately), side-by-side FIFA
  PDF served from the private archive (``WDP_RAW_ARCHIVE_PATH``), and a
  keyboard-first flow (approve on Enter, next on Tab — SPEC §7).

Data comes through the minimal DuckDB loader (:mod:`wdp.review.db`, PLAN A6); the
match and the alias registry are (re)loaded per request so writes reflect
immediately.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates

from wdp.claim import IncidentType
from wdp.entities import EntityResolver, Unresolved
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
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DECISIONS_DIR = REPO_ROOT / "data" / "decisions"
DEFAULT_ALIASES_PATH = REPO_ROOT / "data" / "aliases.yaml"

#: Human-readable source-trust label for the badge (rules/sources.yaml base_trust).
TRUST_LABEL = {1: "authority", 2: "press", 3: "crowd"}
INCIDENT_TYPES = [t.value for t in IncidentType]


def _find_fifa_pdf(raw_archive: Path | None, match_id: str) -> Path | None:
    """First FIFA PDF for a match under the private archive (SPEC §1, §4).

    The fifa_web parser downloads match PDFs into the private raw archive
    (``WDP_RAW_ARCHIVE_PATH``). Search the match's archive subtree for a ``.pdf``.
    """
    if not raw_archive:
        return None
    match_dir = Path(raw_archive) / match_id
    if not match_dir.is_dir():
        return None
    pdfs = sorted(match_dir.rglob("*.pdf"))
    return pdfs[0] if pdfs else None


def _entity_options(resolver: EntityResolver) -> list[dict]:
    """Canonical entities (id/name/kind) for the alias-fix bind dropdown."""
    options: list[dict] = []
    for kind in ("teams", "players", "referees"):
        for cid, entry in (resolver.data.get(kind) or {}).items():
            options.append({"id": cid, "name": entry.get("name", cid), "kind": kind})
    return options


def create_app(
    match_id: str,
    *,
    loader: Callable[[str], ReviewMatch] = load_review_match,
    decisions_dir: Path = DEFAULT_DECISIONS_DIR,
    aliases_path: Path = DEFAULT_ALIASES_PATH,
    raw_archive_path: Path | None = None,
) -> FastAPI:
    """Build the review app for ``match_id``.

    Seams for offline tests: ``loader`` (data), ``decisions_dir`` (decisions YAML),
    ``aliases_path`` (alias registry), ``raw_archive_path`` (FIFA PDF source;
    defaults to ``WDP_RAW_ARCHIVE_PATH``).
    """
    if raw_archive_path is None:
        env_path = os.environ.get("WDP_RAW_ARCHIVE_PATH")
        raw_archive_path = Path(env_path) if env_path else None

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
        resolver = EntityResolver.load(aliases_path)
        pdf = _find_fifa_pdf(raw_archive_path, match_id)
        return templates.TemplateResponse(
            request,
            "queue.html",
            {
                "match": review,
                "clusters": clusters,
                "tier_counts": tier_counts,
                "decisions": decisions,
                "entities": _entity_options(resolver),
                "has_pdf": pdf is not None,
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

    @app.post("/alias", response_class=HTMLResponse)
    async def alias(request: Request) -> HTMLResponse:
        """Inline alias fix (SPEC §7): bind a name to a canonical id, persist, re-resolve.

        Writes ``data/aliases.yaml`` via :meth:`EntityResolver.add_variant` and
        confirms the binding by re-resolving the name against the just-saved
        registry — re-resolution reflects immediately.
        """
        form = await request.form()
        name = str(form.get("name", "")).strip()
        canonical_id = str(form.get("canonical_id", "")).strip()
        if not name or not canonical_id:
            return HTMLResponse("name and canonical_id required", status_code=400)
        resolver = EntityResolver.load(aliases_path)
        try:
            resolver.add_variant(canonical_id, name)  # persists (save=True)
        except (KeyError, ValueError) as exc:
            return templates.TemplateResponse(
                request, "_alias_result.html", {"error": str(exc)}, status_code=400
            )
        # Re-resolution reflects immediately (reload from the just-written file).
        reloaded = EntityResolver.load(aliases_path)
        resolved = reloaded.resolve(name)
        return templates.TemplateResponse(
            request,
            "_alias_result.html",
            {
                "name": name,
                "canonical_id": canonical_id,
                "resolved_id": None if isinstance(resolved, Unresolved) else resolved,
                "canonical_name": reloaded.canonical_name(canonical_id),
            },
        )

    @app.get("/pdf")
    def pdf() -> FileResponse:
        """Serve the match's FIFA PDF from the private archive (SPEC §7 side-by-side)."""
        path = _find_fifa_pdf(raw_archive_path, match_id)
        if path is None:
            return HTMLResponse("no FIFA PDF in private archive", status_code=404)
        return FileResponse(path, media_type="application/pdf", filename=path.name)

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
