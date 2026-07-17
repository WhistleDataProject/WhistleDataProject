"""Review UI part 3 — inline alias fix + FIFA PDF + keyboard flow (SPEC §7, M4).

Acceptance (S17):
- alias fix round-trip (M4 box 3): binding a name writes aliases.yaml and
  re-resolution reflects immediately;
- FIFA PDF renders side by side (M4 box 4): served from the private archive;
- keyboard-first affordances present (approve on Enter, next on Tab).

Offline (SPEC §10): the Starlette TestClient drives the app in-process; the alias
registry is a tmp copy and the private archive is a tmp dir (both via seams).
"""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from wdp.entities import EntityResolver, Unresolved
from wdp.review import create_app
from wdp.review.data import load_review_match

FIXTURE = "fd537409"
REAL_ALIASES = Path(__file__).resolve().parents[1] / "data" / "aliases.yaml"


def tmp_aliases(tmp_path) -> Path:
    dest = tmp_path / "aliases.yaml"
    shutil.copyfile(REAL_ALIASES, dest)
    return dest


def make_pdf(tmp_path) -> Path:
    """A tmp private archive holding a dummy FIFA PDF for the fixture match."""
    pdf = tmp_path / "raw" / FIXTURE / "fifa_web" / "report.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\n%dummy fifa report\n%%EOF\n")
    return tmp_path / "raw"


# --- alias round-trip: resolver (M4 box 3) -----------------------------------


def test_add_variant_round_trip(tmp_path):
    aliases = tmp_aliases(tmp_path)
    r = EntityResolver.load(aliases)
    assert isinstance(r.resolve("Los Tres Leones"), Unresolved)  # unseen name
    r.add_variant("t2", "Los Tres Leones")  # bind to England (persists)
    # Re-resolution reflects immediately, and survives a reload from disk.
    assert r.resolve("Los Tres Leones") == "t2"
    assert EntityResolver.load(aliases).resolve("Los Tres Leones") == "t2"


# --- alias round-trip: through the app ----------------------------------------


def test_alias_endpoint_binds_and_reresolves(tmp_path):
    aliases = tmp_aliases(tmp_path)
    client = TestClient(create_app(FIXTURE, aliases_path=aliases))
    resp = client.post("/alias", data={"name": "Los Che", "canonical_id": "t2"})
    assert resp.status_code == 200
    assert "bound" in resp.text
    # Immediately reflected on disk.
    assert EntityResolver.load(aliases).resolve("Los Che") == "t2"


def test_alias_endpoint_unknown_id_400(tmp_path):
    aliases = tmp_aliases(tmp_path)
    client = TestClient(create_app(FIXTURE, aliases_path=aliases))
    resp = client.post("/alias", data={"name": "X", "canonical_id": "t999"})
    assert resp.status_code == 400


def test_alias_endpoint_conflict_refused(tmp_path):
    aliases = tmp_aliases(tmp_path)
    client = TestClient(create_app(FIXTURE, aliases_path=aliases))
    # "England" already resolves to t2; rebinding it to t1 must be refused.
    resp = client.post("/alias", data={"name": "England", "canonical_id": "t1"})
    assert resp.status_code == 400
    # The registry is unchanged (still resolves to t2).
    assert EntityResolver.load(aliases).resolve("England") == "t2"


def test_alias_endpoint_missing_fields_400(tmp_path):
    aliases = tmp_aliases(tmp_path)
    client = TestClient(create_app(FIXTURE, aliases_path=aliases))
    assert client.post("/alias", data={"name": "", "canonical_id": "t2"}).status_code == 400


def test_queue_lists_canonical_entities_for_binding(tmp_path):
    aliases = tmp_aliases(tmp_path)
    html = TestClient(create_app(FIXTURE, aliases_path=aliases)).get("/").text
    assert "Fix an alias" in html
    assert 'name="canonical_id"' in html
    assert "England" in html  # a canonical entity option


# --- FIFA PDF side by side (M4 box 4) ----------------------------------------


def test_pdf_served_from_private_archive(tmp_path):
    raw = make_pdf(tmp_path)
    client = TestClient(create_app(FIXTURE, raw_archive_path=raw))
    resp = client.get("/pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")


def test_pdf_pane_renders_when_pdf_present(tmp_path):
    raw = make_pdf(tmp_path)
    html = TestClient(create_app(FIXTURE, raw_archive_path=raw)).get("/").text
    assert 'class="layout with-pdf"' in html
    assert '<iframe class="pdf-frame" src="/pdf"' in html


def test_no_pdf_pane_when_archive_absent(tmp_path):
    # No raw archive configured → no PDF pane, and /pdf is a 404.
    client = TestClient(create_app(FIXTURE, raw_archive_path=None))
    html = client.get("/").text
    assert 'class="layout with-pdf"' not in html  # the layout div, not the CSS rule
    assert 'src="/pdf"' not in html
    assert client.get("/pdf").status_code == 404


# --- keyboard-first affordances (SPEC §7) ------------------------------------


def test_keyboard_flow_present():
    client = TestClient(create_app(FIXTURE))
    html = client.get("/").text
    assert "⏎ approve · Tab next" in html  # visible hint
    assert "htmx:afterSwap" in html  # auto-advance script
    assert 'tabindex="0"' in html  # clusters focusable for Tab-nav


def test_approve_is_first_submit_for_enter():
    review = load_review_match(FIXTURE)
    key = review.clusters[0].cluster_key
    html = TestClient(create_app(FIXTURE)).get(f"/cluster/{key}/editor").text
    # Enter triggers the first submit button — it must be Approve.
    approve = html.index('name="action" value="approve"')
    for other in ('value="dispute"', 'value="reject"'):
        assert approve < html.index(other)
