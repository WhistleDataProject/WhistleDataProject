# Capture status — fd537385 (Norway 1–2 England a.e.t., QUARTER_FINALS, extra time)

Retrieved 2026-07-17 ~19:20 UTC. Real fetched bytes only (each source below returned
HTTP 200; nothing fabricated). Fetched via `scripts/build_fixture_corpus.py` using the
real `wdp/archive/` fetchers (rate-limited, project User-Agent). Status covers every
source in `rules/sources.yaml`.

| source_id | status | file | bytes | note |
|---|---|---|---|---|
| fdorg | CAPTURED | `fdorg.json` | 1,051 | raw `/v4/matches/537385`; normalized spine at `data/spine/fd537385.json` (`duration: EXTRA_TIME`) |
| espn | CAPTURED | `espn.json` | 449,790 | `summary?event=760512`; 120 commentary + 52 keyEvents (extra time = richest of the three) |
| guardian | CAPTURED | `guardian.html` | 2,303,886 | MBM live blog, `norway-v-england-world-cup-2026-quarter-final-live`; 22 "VAR" mentions |
| bbc | CAPTURED | `bbc.html` | 1,442,058 | live text `cgl33l55100t`; real minute commentary, 10 "VAR" mentions |
| wikipedia | CAPTURED | `wikipedia.html` | 1,684,238 | `2026_FIFA_World_Cup_knockout_stage` (knockout match reports in stage page) |
| tsdb | **GAP** | — | — | TheSportsDB has ingested only 15 group-stage WC-2026 events (all `intRound=1`); this quarter-final is absent from `eventsday`, `eventsseason`, and `searchevents`. No event id exists to fetch. Supplementary tier-3 source only — not quorum-critical (E7). |
| apifootball | GAP | — | — | API-Football **free plan blocks season 2026**, confirmed live. E6 finding. Needs paid plan. |
| fifa_web | GAP | — | — | No per-match `fifa_match_id` in the fdorg spine; FIFA match-centre pages are JS-shell SPAs with no SSR content. Needs a browser or a verified FIFA id source. |
| fifa_pdf | GAP | — | — | Discovered *from* fifa_web match pages, which are inaccessible above. |

**Browser gaps:** none. No source needs Thomas's browser. The `tsdb` gap is upstream
data absence (TheSportsDB hasn't ingested the knockout), not a browser/auth barrier;
`apifootball` / `fifa_web` / `fifa_pdf` are structural gaps (plan/id/discovery).
