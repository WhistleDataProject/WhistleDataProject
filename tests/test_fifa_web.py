"""fifa_web fetcher: archives HTML, extracts referee crew, downloads report PDFs.

Deterministic, offline: httpx is mocked (MockTransport). The concrete WC-2026
FIFA markup is not available offline, so this asserts against a representative
labelled-officials block (the shape the extractor targets).
"""

import httpx

from wdp.archive.base import USER_AGENT, Fetcher, RateLimiter
from wdp.archive.fifa_web import (
    FifaWebFetcher,
    discover_pdf_links,
    extract_referee_crew,
)
from wdp.archive.store import ArchiveStore

MATCH_ID = "fd537388"
FIFA_MATCH_ID = "400200123"

PAGE_HTML = b"""<html><body>
<section class="match-officials">
  <div><span>Referee</span><span>Ismail Elfath</span></div>
  <div><span>Video Assistant Referee</span><span>Tori Penso</span></div>
  <div><span>Assistant VAR</span><span>Kathryn Nesbitt</span></div>
  <div><span>Assistant Referee 1</span><span>Corey Parker</span></div>
  <div><span>Assistant Referee 2</span><span>Kyle Atkins</span></div>
  <div><span>Fourth Official</span><span>Joe Dickerson</span></div>
</section>
<a href="/documents/match-report.pdf">Match report</a>
<a href="https://cdn.fifa.com/reports/full-time-report.pdf">Full-time report</a>
</body></html>"""

PDF_BYTES = b"%PDF-1.7\n... fake fifa match report ...\n%%EOF"


def _fetcher_for(handler) -> Fetcher:
    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": USER_AGENT}
    )
    return Fetcher(limiter=RateLimiter(min_interval=0.0), client=client)


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.endswith(".pdf"):
        return httpx.Response(200, content=PDF_BYTES, headers={"Content-Type": "application/pdf"})
    return httpx.Response(200, content=PAGE_HTML)


def test_extract_referee_crew_roles():
    crew = extract_referee_crew(PAGE_HTML.decode())
    assert [(m.role, m.name) for m in crew] == [
        ("main", "Ismail Elfath"),
        ("var", "Tori Penso"),
        ("avar", "Kathryn Nesbitt"),
        ("ar1", "Corey Parker"),
        ("ar2", "Kyle Atkins"),
        ("fourth", "Joe Dickerson"),
    ]


def test_discover_pdf_links_absolute_and_relative():
    base = "https://www.fifa.com/en/tournaments/mens/worldcup/canadamexicousa2026/match-center/400200123"
    links = discover_pdf_links(PAGE_HTML.decode(), base)
    assert "https://www.fifa.com/documents/match-report.pdf" in links
    assert "https://cdn.fifa.com/reports/full-time-report.pdf" in links
    assert len(links) == 2  # deduped


def test_fetch_archives_html_crew_and_pdfs(tmp_path):
    seen_urls = []

    def handler(request):
        seen_urls.append(str(request.url))
        return _handler(request)

    store = ArchiveStore(root=tmp_path)
    result = FifaWebFetcher(store=store, fetcher=_fetcher_for(handler)).fetch(
        MATCH_ID, FIFA_MATCH_ID
    )

    # match page GET resolved from rules/sources.yaml + PDF downloads
    assert result.url.endswith(f"/match-center/{FIFA_MATCH_ID}")
    assert any(u.endswith(".pdf") for u in seen_urls)
    assert result.written is True
    assert {m.role for m in result.referees} == {"main", "var", "avar", "ar1", "ar2", "fourth"}

    # HTML archived under fifa_web with a sha256 sidecar
    html_files = list((tmp_path / MATCH_ID / "fifa_web").glob("*.html"))
    assert len(html_files) == 1
    assert html_files[0].with_name(html_files[0].name + ".sha256").is_file()

    # each PDF archived under its own fifa_pdf/{slug} slot with a sha256 sidecar
    pdf_files = list((tmp_path / MATCH_ID / "fifa_pdf").rglob("*.pdf"))
    assert len(pdf_files) == 2
    assert len(result.pdfs) == 2
    for pdf in result.pdfs:
        assert pdf.written is True
        assert len(pdf.sha256) == 64  # sha256 hex from the store sidecar
        assert pdf.archive_path.endswith(".pdf")
    for pf in pdf_files:
        sidecar = pf.with_name(pf.name + ".sha256")
        assert sidecar.is_file()
        assert pf.read_bytes() == PDF_BYTES


def test_second_fetch_is_idempotent(tmp_path):
    fetcher = FifaWebFetcher(store=ArchiveStore(root=tmp_path), fetcher=_fetcher_for(_handler))
    first = fetcher.fetch(MATCH_ID, FIFA_MATCH_ID)
    second = fetcher.fetch(MATCH_ID, FIFA_MATCH_ID)

    assert first.written is True
    assert second.written is False
    assert all(p.written is False for p in second.pdfs)
    assert len(list((tmp_path / MATCH_ID / "fifa_web").glob("*.html"))) == 1
    assert len(list((tmp_path / MATCH_ID / "fifa_pdf").rglob("*.pdf"))) == 2


def test_resolve_url_uses_registry_pattern(tmp_path):
    fetcher = FifaWebFetcher(store=ArchiveStore(root=tmp_path))
    assert fetcher.resolve_url("400200123").endswith("/match-center/400200123")
