# Fixture corpus — candidate matches (T1.1, SPEC §12.5 / §1)

Three real 2026 FIFA World Cup matches, one per profile (SPEC §12.5), selected from
the live football-data.org competition endpoint
(`GET /v4/competitions/WC/matches?status=FINISHED`, 102 finished matches on
2026-07-17). `match_id` = `fd{football-data.org id}` (SPEC §2).

Selection bias toward teams with strong English-language press coverage
(England, Spain) so the Guardian MBM / BBC live-text / Wikipedia sources are
genuinely fetchable — the corpus is only useful if the raw pages exist.

| Profile | match_id | Fixture | Stage | Score | Duration |
|---|---|---|---|---|---|
| Group-stage, VAR-eventful | `fd537409` | England v Croatia | GROUP_L (2026-06-17) | 4–2 | REGULAR |
| Quiet (few incidents) | `fd537369` | Spain v Cape Verde Islands | GROUP_H (2026-06-15) | 0–0 | REGULAR |
| Knockout, extra time | `fd537385` | Norway v England | QUARTER_FINALS (2026-07-11) | 1–2 a.e.t. | EXTRA_TIME |

## Rationale

### `fd537409` — England 4–2 Croatia (group-stage, VAR-eventful)
The strongest available proxy for "heavy VAR / high incident density" in the group
stage: a competitive six-goal game between two major, heavily-covered sides (not a
one-sided blowout, so more contested decisions). Live discovery independently
surfaced a **VAR-ordered penalty retake** in the 12th minute (Kane's first spot-kick
saved, retake ordered for encroachment), plus multiple lead changes — exactly the
kind of episode the pipeline must cluster. VAR-density cannot be measured precisely
yet (parsing is a later milestone, SPEC §12.5), so this is a reasoned proxy pick,
not a measured one.

### `fd537369` — Spain 0–0 Cape Verde Islands (quiet)
A goalless group match against tournament minnows: the canonical "quiet" fixture —
few goals, few cards likely, minimal VAR drama — while still being a Spain game with
full Guardian/BBC/Wikipedia coverage. Good adversarial test for the pipeline: it
should find **little to no** incident signal here, guarding against false positives.

### `fd537385` — Norway 1–2 England a.e.t. (knockout, extra time)
A genuine extra-time knockout (fdorg `score.duration == EXTRA_TIME`; England's
winner came in ET), satisfying the "knockout that went to extra time" profile.
Chosen over other ET knockouts (e.g. Argentina–Switzerland QF) for the dense
English-language press coverage an England knockout attracts, maximising real
captured bytes across Guardian/BBC/Wikipedia.

**Note on the existing `fd537388` spine.** A real spine for the semi-final
England–Argentina (`fd537388`) already existed in `data/spine/`. It was *not* reused
as the knockout candidate because that match finished in `REGULAR` time (2–1, no
extra time) and so does not fit the "extra time" profile. It is left untouched;
no fixtures were captured for it.

## Per-source identifiers resolved (not derivable from the fdorg spine, SPEC §2)

Recorded here (and in `scripts/build_fixture_corpus.py`) with discovery method:

| Source | fd537409 | fd537369 | fd537385 | How discovered |
|---|---|---|---|---|
| espn (event id) | 760437 | 760428 | 760512 | ESPN `fifa.world/scoreboard?dates=YYYYMMDD`, matched by team names |
| guardian (slug) | `2026/jun/17/england-v-croatia-world-cup-2026-live-updates` | `2026/jun/15/spain-v-cape-verde-world-cup-2026-live` | `2026/jul/11/norway-v-england-world-cup-2026-quarter-final-live` | Guardian per-team RSS (`/football/{team}/rss`) + live-URL probing |
| wikipedia (title) | `2026_FIFA_World_Cup_Group_L` | `2026_FIFA_World_Cup_Group_H` | `2026_FIFA_World_Cup_knockout_stage` | Article-title probe (HTTP 200); per-match report lives in the stage page |
| tsdb (event id) | 2391743 | 2391739 | — (gap) | TheSportsDB `eventsday.php?d=DATE&s=Soccer`; knockout not ingested |
| bbc (cps asset id) | cp36z3qpzrxt | cr7xnk3eygxt | cgl33l55100t | BBC `scores-fixtures/{date}` index page carries `/sport/football/live/{id}` links, mapped by team names |

**BBC finding update (vs S3).** S3 concluded the BBC cps asset id was not derivable
without a browser/private API. That holds for the *tournament fixtures* page, but the
dated **`/sport/football/scores-fixtures/{YYYY-MM-DD}`** index page *does* embed the
per-match `/sport/football/live/{cps_id}` links, mappable to a match by the team names
in the surrounding markup. All three BBC live-text pages were captured programmatically
this way (1.4–1.8 MB each, real minute commentary). No human browser was required.
