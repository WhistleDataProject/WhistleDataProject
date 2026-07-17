# Capture status — fd537409 (England 4–2 Croatia, GROUP_L, VAR-eventful)

Retrieved 2026-07-17 ~19:20 UTC. Real fetched bytes only (each source below returned
HTTP 200; nothing fabricated). Fetched via `scripts/build_fixture_corpus.py` using the
real `wdp/archive/` fetchers (rate-limited, project User-Agent). Status covers every
source in `rules/sources.yaml`.

| source_id | status | file | bytes | note |
|---|---|---|---|---|
| fdorg | CAPTURED | `fdorg.json` | 982 | raw `/v4/matches/537409`; normalized spine at `data/spine/fd537409.json` |
| espn | CAPTURED | `espn.json` | 440,822 | `summary?event=760437`; 111 commentary + 32 keyEvents |
| guardian | CAPTURED | `guardian.html` | 1,610,956 | MBM live blog, `england-v-croatia-world-cup-2026-live-updates` |
| bbc | CAPTURED | `bbc.html` | 1,765,207 | live text `cp36z3qpzrxt`; real minute commentary (115 "Kane", VAR mentions) |
| wikipedia | CAPTURED | `wikipedia.html` | 547,393 | `2026_FIFA_World_Cup_Group_L` (match report in stage page) |
| tsdb | CAPTURED | `tsdb.json` | 2,504 | `lookuptimeline.php?id=2391743`; 5 timeline entries (sparse but real) |
| apifootball | GAP | — | — | API-Football **free plan blocks season 2026** ("try from 2022 to 2024"), confirmed live. E6 finding. Needs paid plan. |
| fifa_web | GAP | — | — | No per-match `fifa_match_id` in the fdorg spine; the discovered match-centre URL returns a ~4.5 KB JS shell (no team names / SSR content). Needs a browser or a verified FIFA id source. |
| fifa_pdf | GAP | — | — | Discovered *from* fifa_web match pages, which are inaccessible above; nothing to download. |

No source for this match requires Thomas's browser: all six registry sources that are
reachable at all were captured. `apifootball` / `fifa_web` / `fifa_pdf` are structural
gaps (plan/id/discovery), not browser gaps.
