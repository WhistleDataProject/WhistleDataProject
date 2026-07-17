"""fifa_web parser: referee crew extraction, and no incident claims (SPEC §4/§3.3, T2.6).

HONESTY NOTE: there is NO ``fifa_web`` golden fixture for any match — no fifa_web raw was
captured in ``fixtures/`` (the concrete WC-2026 FIFA match markup was not resolvable offline;
see ``wdp/archive/fifa_web.py``). So this parser is exercised against REPRESENTATIVE markup of
the shape the extractor targets, not a real archived page; the crew results here are
illustrative and must be re-checked by Thomas against real FIFA pages before use.

fifa_web is an authority *framing* source (SPEC §4 / §11): its payload is the referee crew
(SPEC §3.3 roles main/var/avar/ar1/ar2/fourth), not a minute-stamped incident timeline. A
:class:`~wdp.claim.Claim` is a minute-stamped incident and §3.3 has no "referee" type, so the
honest behaviour is that ``parse`` emits NO claims (it does not fabricate minutes/types), while
``parse_referee_crew`` returns the structured crew.
"""

from wdp.parsers import fifa_web

RETRIEVED_AT = "2026-07-17T19:20:00Z"

PAGE_HTML = """<html><body>
<section class="match-officials">
  <div><span>Referee</span><span>Ismail Elfath</span></div>
  <div><span>Video Assistant Referee</span><span>Tori Penso</span></div>
  <div><span>Assistant VAR</span><span>Kathryn Nesbitt</span></div>
  <div><span>Assistant Referee 1</span><span>Corey Parker</span></div>
  <div><span>Assistant Referee 2</span><span>Kyle Atkins</span></div>
  <div><span>Fourth Official</span><span>Joe Dickerson</span></div>
</section>
</body></html>"""


def test_parse_emits_no_incident_claims():
    """fifa_web carries no minute-stamped incidents -> parse returns []."""
    assert fifa_web.parse(PAGE_HTML, match_id="fd537409", retrieved_at=RETRIEVED_AT) == []
    # Empty/irrelevant HTML likewise yields nothing (never fabricates).
    assert fifa_web.parse("<html></html>", match_id="fd537409", retrieved_at=RETRIEVED_AT) == []


def test_parse_referee_crew_roles():
    crew = fifa_web.parse_referee_crew(PAGE_HTML)
    by_role = {member.role: member.name for member in crew}
    assert by_role["main"] == "Ismail Elfath"
    assert by_role["var"] == "Tori Penso"
    assert by_role["avar"] == "Kathryn Nesbitt"
    assert by_role["ar1"] == "Corey Parker"
    assert by_role["ar2"] == "Kyle Atkins"
    assert by_role["fourth"] == "Joe Dickerson"


def test_parse_referee_crew_accepts_bytes_and_is_deterministic():
    a = fifa_web.parse_referee_crew(PAGE_HTML.encode("utf-8"))
    b = fifa_web.parse_referee_crew(PAGE_HTML)
    assert [(m.role, m.name) for m in a] == [(m.role, m.name) for m in b]
    assert len(a) == 6
