"""FIFA.com match-page fetcher (SPEC §4 fifa_web + fifa_pdf ingestion).

fifa_web (FIFA, base_trust 1, ``rules/sources.yaml``) is an *authority* framing
source (SPEC §4 / §11): its public match pages carry the schedule, result, and
the full **referee crew** (SPEC §3.3 roles: main/var/avar/ar1/ar2/fourth). Each
match page also links one or more **FIFA match-report PDFs**; this module
discovers those links, downloads every PDF, and archives them under the sibling
``fifa_pdf`` source slot (SPEC §4: "PDF links discovered and downloaded to the
private archive with sha256 recorded"). PDF *parsing* is out of scope and happens
on demand in a later milestone (brief §7) — here we only fetch + archive + hash.

Every GET is routed through the rate-limited :class:`wdp.archive.base.Fetcher`
(1 req/sec/domain, identified UA, no 403 retry — SPEC §4). The raw match HTML and
each PDF are stored verbatim to the private archive via
:class:`wdp.archive.store.ArchiveStore`; the store writes a ``.sha256`` sidecar per
payload (reused here, no re-hashing), so a re-run is a no-op (M0 idempotency).

url_pattern (partial VERIFY): the FIFA match-center base path
``https://www.fifa.com/en/tournaments/mens/worldcup/canadamexicousa2026/match-center``
was confirmed live (200) 2026-07-17. The per-match ``{fifa_match_id}`` suffix
could not be resolved to a concrete WC-2026 match without a real FIFA match id
(none is present in the football-data.org spine); see ``rules/sources.yaml``.
Resolved from the registry at fetch time.

Referee-crew extraction targets FIFA's labelled match-officials block
(role-label followed by official name). The concrete WC-2026 markup was not
available offline for a golden fixture, so the extractor is deliberately
tolerant (labels resolved case-insensitively, most-specific role first) and
returns whatever labelled officials it finds; tightening it against real
archived HTML is a later-milestone parse task (cf. bbc/guardian FETCH-only note).
"""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from pydantic import BaseModel, Field

from wdp.archive.base import Fetcher
from wdp.archive.sources import resolve_url
from wdp.archive.store import ArchiveStore

SOURCE_ID = "fifa_web"
PDF_SOURCE_ID = "fifa_pdf"
EXT = "html"
PDF_EXT = "pdf"

#: Role-label -> SPEC §3.3 ``referee role``. Ordered most-specific first so a
#: substring test resolves e.g. "Video Assistant Referee" to ``var`` (not ``main``)
#: and "Assistant VAR" to ``avar`` (not ``var``). ``main`` is last: bare "Referee".
_ROLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("avar", ("assistant video assistant referee", "assistant var", "avar",
              "second video assistant referee")),
    ("ar1", ("assistant referee 1", "first assistant referee", "assistant referee i")),
    ("ar2", ("assistant referee 2", "second assistant referee", "assistant referee ii")),
    ("fourth", ("fourth official", "4th official")),
    ("var", ("video assistant referee", "var")),
    ("main", ("referee",)),
]

#: hrefs/src or bare URLs ending in .pdf (optional query string).
_PDF_ATTR_RE = re.compile(
    r"""(?i)(?:href|src)\s*=\s*["']([^"']+?\.pdf(?:\?[^"']*)?)["']"""
)
_PDF_BARE_RE = re.compile(r"""(?i)https?://[^\s"'<>]+?\.pdf(?:\?[^\s"'<>]*)?""")


def _role_for_label(label: str) -> str | None:
    """Map a match-officials label to a SPEC §3.3 role, or ``None`` if not one."""
    text = label.strip().lower()
    if not text or len(text) > 48:
        return None
    for role, keywords in _ROLE_KEYWORDS:
        if any(kw in text for kw in keywords):
            return role
    return None


class _TextSegments(HTMLParser):
    """Collect non-empty visible text segments (drops <script>/<style>)."""

    _SKIP = {"script", "style", "noscript"}

    def __init__(self) -> None:
        super().__init__()
        self.segments: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._skip_depth:
            return
        text = data.strip()
        if text:
            self.segments.append(text)


def _looks_like_name(text: str) -> bool:
    """A plausible official name: has a letter, not itself a role label."""
    return bool(re.search(r"[A-Za-z]", text)) and _role_for_label(text) is None


def extract_referee_crew(html: str) -> list["RefereeCrewMember"]:
    """Extract the labelled referee crew from FIFA match-page HTML (SPEC §3.3).

    Handles both inline ``Label: Name`` segments and adjacent ``Label`` / ``Name``
    segments. Deduplicates on ``(role, name)``; returns crew in page order.
    """
    parser = _TextSegments()
    parser.feed(html)

    # Split any "Label: Name" segments into two so both forms unify.
    segments: list[str] = []
    for seg in parser.segments:
        if ":" in seg:
            label, _, rest = seg.partition(":")
            if _role_for_label(label) is not None and rest.strip():
                segments.append(label.strip())
                segments.append(rest.strip())
                continue
        segments.append(seg)

    crew: list[RefereeCrewMember] = []
    seen: set[tuple[str, str]] = set()
    for i, seg in enumerate(segments):
        role = _role_for_label(seg)
        if role is None:
            continue
        name = None
        for j in range(i + 1, min(i + 3, len(segments))):
            if _looks_like_name(segments[j]):
                name = segments[j]
                break
        if name is None:
            continue
        key = (role, name)
        if key in seen:
            continue
        seen.add(key)
        crew.append(RefereeCrewMember(name=name, role=role))
    return crew


def _pdf_slot(url: str) -> str:
    """Per-PDF archive slot ``fifa_pdf/{slug}``.

    Each discovered report PDF gets its own slot so the ArchiveStore's
    "identical to the latest payload" idempotency holds *per document* — several
    distinct PDFs sharing one ``fifa_pdf`` slot would otherwise re-write on every
    pass (the store only compares against the single most-recent payload).
    """
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    name = re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-").lower()
    if not slug:
        slug = hashlib.sha256(url.encode()).hexdigest()[:12]
    return f"{PDF_SOURCE_ID}/{slug}"


def discover_pdf_links(html: str, base_url: str) -> list[str]:
    """Return absolute FIFA match-report PDF URLs discovered in ``html``.

    Scans both ``href``/``src`` attributes and bare URLs (JSON payloads).
    Relative links are resolved against ``base_url``; order preserved, deduped.
    """
    found: list[str] = []
    seen: set[str] = set()
    for match in _PDF_ATTR_RE.findall(html):
        url = urljoin(base_url, match)
        if url not in seen:
            seen.add(url)
            found.append(url)
    for url in _PDF_BARE_RE.findall(html):
        if url not in seen:
            seen.add(url)
            found.append(url)
    return found


# --- result models ------------------------------------------------------------


class RefereeCrewMember(BaseModel):
    name: str
    role: str  # SPEC §3.3: main|var|avar|ar1|ar2|fourth


class PdfArchiveResult(BaseModel):
    url: str
    archive_path: str
    sha256: str
    written: bool  # False => identical to the latest archived PDF (idempotent)


class FifaWebResult(BaseModel):
    """Outcome of one fifa_web fetch+archive pass (HTML crew + discovered PDFs)."""

    source_id: str = SOURCE_ID
    match_id: str
    url: str
    archive_path: str
    written: bool
    referees: list[RefereeCrewMember] = Field(default_factory=list)
    pdfs: list[PdfArchiveResult] = Field(default_factory=list)


class FifaWebFetcher:
    """Fetch + archive a FIFA match page: referee crew + discovered report PDFs.

    The match HTML is archived under ``{match_id}/fifa_web``; each discovered PDF
    under its own ``{match_id}/fifa_pdf/{slug}`` slot (ext ``pdf``), each with the
    store's ``.sha256`` sidecar. Crew extraction is best-effort structured
    metadata; PDF parsing is deferred (brief §7).
    """

    def __init__(
        self,
        store: ArchiveStore,
        fetcher: Fetcher | None = None,
        sources_path: str | Path | None = None,
    ):
        self._store = store
        self._fetcher = fetcher or Fetcher()
        self._sources_path = sources_path

    def resolve_url(self, fifa_match_id: str) -> str:
        """Resolve the ``rules/sources.yaml`` url_pattern for ``fifa_match_id``."""
        return resolve_url(SOURCE_ID, self._sources_path, fifa_match_id=fifa_match_id)

    def fetch(self, match_id: str, fifa_match_id: str) -> FifaWebResult:
        """GET the match page, archive HTML, extract crew, archive each PDF."""
        url = self.resolve_url(fifa_match_id)
        response = self._fetcher.get(url)
        html = response.text
        path, written = self._store.save(match_id, SOURCE_ID, response.content, EXT)

        referees = extract_referee_crew(html)
        pdfs = [self._archive_pdf(match_id, pdf_url) for pdf_url in discover_pdf_links(html, url)]

        return FifaWebResult(
            match_id=match_id,
            url=url,
            archive_path=str(path),
            written=written,
            referees=referees,
            pdfs=pdfs,
        )

    def _archive_pdf(self, match_id: str, pdf_url: str) -> PdfArchiveResult:
        """Download one PDF and archive it under fifa_pdf; reuse the sha256 sidecar."""
        response = self._fetcher.get(pdf_url)
        path, written = self._store.save(match_id, _pdf_slot(pdf_url), response.content, PDF_EXT)
        sidecar = path.with_name(path.name + ".sha256")
        sha256 = sidecar.read_text().strip() if sidecar.is_file() else ""
        return PdfArchiveResult(
            url=pdf_url, archive_path=str(path), sha256=sha256, written=written
        )
