"""Review UI FastAPI app — skeleton + queue view (SPEC §7, M4 part 1/3).

Single process, localhost (SPEC §7; PLAN decision 4: FastAPI + HTMX). ``wdp
review`` starts it. This first slice ships the app skeleton and the QUEUE VIEW:
candidate clusters ordered Tier C first, each with its claims' quotes, source
badges, and archive links (M4 box 2). The draft editor + decisions writing
(T4.5) and alias-fix + PDF viewer (T4.6) land in later slices; the templates and
routes are laid out to grow into them.

Data comes through the minimal DuckDB loader (:mod:`wdp.review.db`, PLAN A6). The
match is (re)loaded per request so later slices' writes reflect immediately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from wdp.review.data import ReviewMatch, load_review_match
from wdp.review.db import build_db, queue_rows

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

#: Human-readable source-trust label for the badge (rules/sources.yaml base_trust).
TRUST_LABEL = {1: "authority", 2: "press", 3: "crowd"}


def create_app(
    match_id: str,
    *,
    loader: Callable[[str], ReviewMatch] = load_review_match,
) -> FastAPI:
    """Build the review app for ``match_id`` (``loader`` is a seam for tests)."""
    app = FastAPI(title="wdp review", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["trust_label"] = lambda t: TRUST_LABEL.get(t, "unknown")

    @app.get("/", response_class=HTMLResponse)
    def queue(request: Request) -> HTMLResponse:
        review = loader(match_id)
        con = build_db(review)
        try:
            clusters = queue_rows(con)
        finally:
            con.close()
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
            },
        )

    @app.get("/healthz", response_class=HTMLResponse)
    def healthz() -> HTMLResponse:  # trivial liveness for `wdp review`
        return HTMLResponse("ok")

    return app
