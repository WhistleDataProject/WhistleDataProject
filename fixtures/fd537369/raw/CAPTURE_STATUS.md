# Capture status — fd537369 (Spain 0–0 Cape Verde Islands, GROUP_H, quiet)

Retrieved 2026-07-17 ~19:20 UTC. Real fetched bytes only (each source below returned
HTTP 200; nothing fabricated). Fetched via `scripts/build_fixture_corpus.py` using the
real `wdp/archive/` fetchers (rate-limited, project User-Agent). Status covers every
source in `rules/sources.yaml`.

| source_id | status | file | bytes | note |
|---|---|---|---|---|
| fdorg | CAPTURED | `fdorg.json` | 997 | raw `/v4/matches/537369`; normalized spine at `data/spine/fd537369.json` |
| espn | CAPTURED | `espn.json` | 390,841 | `summary?event=760428`; 98 commentary + 31 keyEvents |
| guardian | CAPTURED | `guardian.html` | 1,058,377 | MBM live blog, `spain-v-cape-verde-world-cup-2026-live` |
| bbc | CAPTURED | `bbc.html` | 1,636,563 | live text `cr7xnk3eygxt`; real minute commentary |
| wikipedia | CAPTURED | `wikipedia.html` | 536,104 | `2026_FIFA_World_Cup_Group_H` (match report in stage page) |
| tsdb | CAPTURED | `tsdb.json` | 2,549 | `lookuptimeline.php?id=2391739`; 5 timeline entries (sparse but real) |
| apifootball | GAP | — | — | API-Football **free plan blocks season 2026**, confirmed live. E6 finding. Needs paid plan. |
| fifa_web | GAP | — | — | No per-match `fifa_match_id` in the fdorg spine; FIFA match-centre pages are JS-shell SPAs with no SSR content. Needs a browser or a verified FIFA id source. |
| fifa_pdf | GAP | — | — | Discovered *from* fifa_web match pages, which are inaccessible above. |

No source for this match requires Thomas's browser: every reachable registry source was
captured. `apifootball` / `fifa_web` / `fifa_pdf` are structural gaps (plan/id/discovery).
