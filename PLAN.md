# Whistle Data Project: Implementation Plan (PLAN.md)

Derived from project-brief-wdp-v2.md (context), SPEC.md (instruction), and
MILESTONES.md (sequence). SPEC overrides the brief; MILESTONES defines order
and done-ness. Written 2026-07-17. **All open decisions in §6 signed off by
Thomas 2026-07-17** — launch target Aug 16, SPEC defaults confirmed.

---

## 1. Execution overview

**Calendar reality.** Today is July 17, 2026. The third-place match is July 18
and the final is July 19. That means ~102 of 104 matches are already played:
"daily archiving" is really an **immediate backfill emergency** plus live
capture of the last two matches. Press live-text pages persist, but FIFA match
pages, PDFs, and the draw-procedure pages are the assets most likely to vanish
post-tournament. The archiver (M0) must exist and have run the full backfill
within days — every day it doesn't run is data at risk. The second hard
deadline is launch: the brief budgets 4–6 weeks of focused side-project work,
so the realistic launch window is mid-to-late August 2026 ("shortly after the
final" — see contradiction C4 in §6). The date, once set, does not bend; scope
does (MILESTONES M8).

**Critical path.**

```
M0 archiver + backfill  ──►  M1 fixtures/spine/aliases  ──►  M2 parsers+claims
      (days, NOW)                (days)                          (week)
                                                                   │
                                                                   ▼
M8 launch  ◄──  M6 site  ◄──  M5 build/export  ◄──  M4 extract+UI+canon  ◄──  M3 clustering
  (days)         (week)          (week)              (1.5 wk, biggest)          (week)
```

M7 (methodology + external review) runs as a parallel thread from week 1, not
from M5: reviewer recruitment has the longest human lead time in the project,
and the PREREGISTRATION.md skeleton must be committed early so its git
timestamp predates any results (M7 acceptance).

**What runs in parallel.**
- The backfill (M0) runs wall-clock in the background while M1 starts.
- Thomas's daily review ritual (from M4 acceptance) runs parallel to M5 build
  work — backlog burn-down and build-pipeline development don't contend.
- M6 site scaffolding can begin as soon as M5's dist/ shapes exist, before all
  stats land.
- M7 documents are written alongside M5 and gate M8, not M6.

**Where Thomas is a hard dependency.**
1. **Now (week 1):** API keys in `.env`; GitHub org/repo + registrar (before
   any public mention); fixture-match selection and raw page saving (SPEC §12.5
   — "the one task only a human with a browser should do"); PREREGISTRATION.md
   skeleton content; reviewer recruitment kickoff; ToS checks (TheSportsDB
   redistribution, fdorg/API-Football alignment with the publication boundary).
2. **M2/M3:** hand-verifying golden claims and golden clusters — fixtures
   define correctness, so goldens are human-certified, not generated-and-trusted.
3. **M4 onward:** the daily review ritual; ~104-match backlog burned down
   within one week of the UI going live.
4. **M7/M8:** PREREGISTRATION.md final content, METHODOLOGY.md, reviewer
   sign-off, the article.

**The two hard external deadlines.**
1. **Archiving: immediate.** Backfill of all played matches complete within
   days; draw-procedure pages captured now (brief §12.8); last two matches
   captured live.
2. **Launch: shortly after the final.** Target mid-to-late August; M8's date is
   fixed once announced, and the cut order under pressure is defined in §4.

---

## 2. Work breakdown per milestone

Effort key: **S** = half a session or less, **M** = one full session,
**L** = spans sessions (split shown in §5). Every task cites the SPEC section
or MILESTONES criterion it traces to.

### M0: Repo bootstrap + archiver (URGENT, days)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T0.1 | Repo scaffold: uv project, typer CLI skeleton, env handling, gitignore for `build/`, MIT license, directory tree | `pyproject.toml`, `wdp/cli.py`, `.env.example`, `.gitignore`, `LICENSE`, empty `data/ rules/ fixtures/ dist/ tests/` tree | SPEC §1, §9; M0 scope | S | — |
| T0.2 | Source registry with url_patterns, base_trust, license_notes for all 9 sources | `rules/sources.yaml` | SPEC §4, brief §6.3 registry policy | S | T0.1 |
| T0.3 | Archive core: per-domain rate limiter (1 req/s), identified UA, no-retry-on-403, private-archive writer (`{match_id}/{source_id}/{timestamp}.html\|json`), checksum-based idempotency | `wdp/archive/base.py`, `wdp/archive/store.py` | SPEC §4 politeness; M0 idempotence + rate-limiter criteria | M | T0.1 |
| T0.4 | Spine fetchers: fdorg (fixtures, results, lineups, referees; writes normalized spine JSON) + apifootball cross-check; **E6 spike**: verify sub-minute lineup/substitution data | `wdp/archive/fdorg.py`, `wdp/archive/apifootball.py`, `data/spine/{match_id}.json` | SPEC §4 fdorg/apifootball; brief §12.2 | M | T0.3, API keys (Thomas) |
| T0.5 | Press fetchers: bbc, guardian live-text HTML; espn commentary JSON | `wdp/archive/bbc.py`, `wdp/archive/guardian.py`, `wdp/archive/espn.py` | SPEC §4 | M | T0.3 |
| T0.6 | fifa_web fetcher (match page HTML, referee crew source, PDF discovery + download + sha256 record); wikipedia; tsdb | `wdp/archive/fifa_web.py`, `wdp/archive/wikipedia.py`, `wdp/archive/tsdb.py` | SPEC §4; brief §7 FIFA PDF policy | M | T0.3 |
| T0.7 | CLI wiring: `wdp archive --match <id>` and `--since <date>` (match list from fdorg competition fixtures) | `wdp/cli.py` | M0 acceptance boxes 1–2 | S | T0.4–T0.6 |
| T0.8 | Actions daily workflow: runs archive (grows into full `wdp daily` as M2/M3 land), commits only `data/spine/` at this stage, secrets = two data API tokens only | `.github/workflows/daily.yml` | SPEC §8 daily, §9; M0 acceptance box 4 | S | T0.7, repo on GitHub (Thomas) |
| T0.9 | **Backfill execution**: all played WC 2026 matches into the private archive; draw-procedure pages captured; live capture of the last two matches | private archive (wdp-raw-archive) | M0 acceptance box 3; brief §12.1, §12.4, §12.8 | M (mostly wall-clock) | T0.7, `WDP_RAW_ARCHIVE_PATH` (Thomas) |

Acceptance mapping: T0.3 → idempotence + rate-limiter boxes; T0.7 → `--match`/`--since`
boxes; T0.8 → Actions-green box; T0.9 → backfill box.

### M1: Fixtures + spine + aliases (days)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T1.1 | Fixture matches: after the backfill (T0.9), **Claude proposes 3 candidates** from archived coverage (one VAR-heavy group match, one quiet match, one knockout with extra time); **Thomas approves and saves raw pages** for all sources | `fixtures/{match_id}/raw/...` | SPEC §12.5 [CONFIRM 5, signed off]; M1 acceptance box 1 | S + Human | T0.9 |
| T1.2 | Spine normalization hardened: lineups with substitution minutes in spine JSON for the 3 fixtures; if fdorg lacks sub minutes, prove the apifootball fallback | `wdp/archive/fdorg.py`, `data/spine/` | M1 acceptance box 2 (E6); brief §8.1 check 3 | M | T0.4 |
| T1.3 | Alias table seeded from spine: mint canonical `p{n}/t{n}/r{n}` integer IDs | `data/aliases.yaml` | SPEC §2; brief §6.4 entity resolution | S | T1.2 |
| T1.4 | Entity resolution functions: name-string → canonical ID, romanization/diacritic variants, explicit `unresolved` markers (never guesses) | `wdp/entities.py` (see assumption A1) | M1 acceptance box 3; brief §6.4 | M | T1.3 |

### M2: Parsers + claims (week)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T2.1 | Claim model, deterministic `claim_id` (sha256 recipe per SPEC §2), minute model, JSONL writer | `wdp/models.py`, `data/claims/{match_id}/{source_id}.jsonl` | SPEC §2, §3.1–3.3 | S | T1.4 |
| T2.2 | bbc parser against fixture raw | `wdp/parsers/bbc.py` | SPEC §4; M2 acceptance box 1 | M | T2.1, T1.1 |
| T2.3 | guardian parser | `wdp/parsers/guardian.py` | same | M | T2.1, T1.1 |
| T2.4 | espn parser (structured JSON — cheapest) | `wdp/parsers/espn.py` | same | S | T2.1, T1.1 |
| T2.5 | wikipedia + fifa_web parsers | `wdp/parsers/wikipedia.py`, `wdp/parsers/fifa_web.py` | same | M | T2.1, T1.1 |
| T2.6 | tsdb parser (supplementary attester) | `wdp/parsers/tsdb.py` | same | S | T2.1, T1.1 |
| T2.7 | Golden claims authored for the 3 fixtures, **hand-verified by Thomas** | `fixtures/{match_id}/golden/claims.jsonl` | SPEC §4 "fixtures define correctness"; M2 box 1 | M + human | T2.2–T2.6 |
| T2.8 | Snapshot queue: archive.org save-page, retry with backoff, `archive_status` state machine mutating the two allowed claim fields in place; `wdp snapshot --retry` | `wdp/archive/snapshot.py`, `wdp/cli.py` | SPEC §3.2 mutability exception; brief §6.3 E2; M2 box 3 | M | T2.1 |
| T2.9 | Full-corpus parse of all archived real matches (errors logged, never fatal); extend `daily.yml` to parse + snapshot + commit `data/claims/` | `wdp/cli.py` (`wdp claims`), `.github/workflows/daily.yml` | M2 box 4; SPEC §8 daily | M | T2.2–T2.8 |

### M3: Clustering + shadow scorer (week — hardest pure-logic milestone)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T3.1 | Cluster core: period-aware minute comparison (minute+added, ±2), type grouping, deterministic `cluster_key` = sha256(match_id, type_group, minute bucket) | `wdp/cluster/` | SPEC §5; M3 boxes 1–2 | M | T2.7 |
| T3.2 | Edge heuristics as first-class code: VAR-episode merging (check + overturn + no_change = one cluster), writeup lag ≤ 4 min, stoppage-time notation, entity-conflict splitting after alias resolution | `wdp/cluster/` | SPEC §5 rules; brief §6.1 | M | T3.1 |
| T3.3 | Golden clusters for fixtures (each edge case covered by ≥1 fixture case), hand-verified | `fixtures/{match_id}/golden/clusters.yaml` (assumption A2) | M3 box 1 | M + human | T3.2 |
| T3.4 | Shadow scorer: field-level agreement scoring, attestation quorum with the E7 tier-1/2 requirement, spine-consistency check (player on pitch at that minute), tier assignment A/B/C, evidence vector persisted | `wdp/score/`, `rules/scoring.yaml` | brief §8.1; M3 box 3 | M | T3.2, T1.2 |
| T3.5 | Coverage density per match (count of independent VAR attesters), emitted with cluster/score output | `wdp/score/` | brief §5.1 R2 mitigation; M3 box 4 | S | T3.4 |
| T3.6 | Extend `daily.yml` to full `wdp daily` (archive → parse → snapshot → cluster) | `.github/workflows/daily.yml` | SPEC §8 | S | T3.2 |

### M4: Extraction + review UI + canon (1.5 weeks — the biggest milestone, per brief 9.1)

The review UI is the largest single item in the plan. It is budgeted as a real
internal app across three sessions, because if the daily ritual is miserable
the backlog eats the tournament (brief §11 risk 1).

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T4.1 | IncidentDraft strict JSON Schema in repo + validation (violation = failure, retry once, then Tier B) | `wdp/extract/incident_draft.schema.json` (A3), `wdp/extract/draft.py` | SPEC §3.7 | S | T3.4 |
| T4.2 | Provider abstraction: `extract(claims_in_cluster, spine_context) -> IncidentDraft`; claude-code + codex-cli headless (verify current CLI flags at build time) + ollama; `WDP_EXTRACTORS` config; `extracted_by` recorded | `wdp/extract/providers/` | SPEC §6, §9; brief §9 LLM extraction | M | T4.1 |
| T4.3 | Consensus comparator: exact on match/type/overturned/roles/entities, minute ±1, free text ignored; mismatch = Tier B routing signal (informational, gates nothing in v1) | `wdp/extract/consensus.py` | SPEC §6; brief §8.1 check 4 | S | T4.2 |
| T4.4 | Review UI part 1 — app skeleton + queue: FastAPI + HTMX single process, minimal DuckDB load of claims/clusters/spine (A6), queue ordered Tier C first, per-cluster claims with quotes, source badges, archive links | `wdp/review/` | SPEC §7; M4 box 2 | L (session 1 of 3) | T4.3 |
| T4.5 | Review UI part 2 — draft editor (type, minute, participants fed by spine lineups) + approve/reject/dispute writing decisions YAML with `cluster_key`, `incident_seq`, overrides, citation roles | `wdp/review/`, `data/decisions/{match_id}.yaml` | SPEC §3.5, §7 | L (session 2 of 3) | T4.4 |
| T4.6 | Review UI part 3 — inline alias fix (writes `aliases.yaml`, re-resolution reflects immediately), side-by-side FIFA PDF from private archive, keyboard-first flow (approve on Enter, next on Tab, <15 s per clean incident) | `wdp/review/`, `data/aliases.yaml` | SPEC §7; M4 boxes 2–4; MILESTONES risk "never cut alias-fix or PDF viewer" | L (session 3 of 3) | T4.5 |
| T4.7 | `wdp canon`: decisions + claims → canonical incidents; citations derived at approval (`supports` assigned); `incident_id` from recorded seq; assessments file read-in | `wdp/canon/`, `data/assessments/{match_id}.yaml` | SPEC §3.4–3.6; brief §6.3 E1 | M | T4.5 |
| T4.8 | Golden incidents for fixtures, hand-verified; canon reproduces them | `fixtures/{match_id}/golden/incidents.yaml` | M4 box 5 | S + human | T4.7 |
| T4.9 | **Daily ritual live**: Thomas reviews real matches; ~104-match backlog burned down within one week (runs parallel to M5 dev) | `data/decisions/`, `data/aliases.yaml` | M4 box 6 | Human (week, wall-clock) | T4.6, T4.7 |

### M5: Deterministic build + published data (week)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T5.1 | Full deterministic DuckDB rebuild from `data/` + `rules/` (extends the M4 minimal loader; stable ordering everywhere) | `wdp/build/duckdb.py`, `build/wdp.duckdb` (gitignored) | SPEC §8 step 1, §1 rule; brief §6.4 E5 | M | T4.7 |
| T5.2 | Attribution engine: Layer 2 FAVOURS/AGAINST derived from Layer 1 by versioned rules; `ruleset_version` stamped; rule change ⇒ only derived tables change | `rules/attribution.yaml`, `wdp/build/attribution.py` | SPEC §8 step 2; brief §6.2 E3; M5 box 2 | M | T5.1 |
| T5.3 | Parquet export behind an **allowlist**: incidents, participants, citations, attributions, assessments, referees, coverage_density + minimal match framing from redistribution-safe origins; spine-only columns never exported. dist README with per-table provenance, CC BY 4.0 license file, assessments disclaimer | `wdp/build/export.py`, `dist/data/*.parquet`, `dist/data/README.md`, `dist/data/LICENSE` | SPEC §8 step 3, §11; M5 boxes 3–4 | M | T5.2 |
| T5.4 | Determinism hardening: `wdp build` twice = byte-identical `dist/` | `wdp/build/` | SPEC §10; M5 box 1 | S | T5.3 |
| T5.5 | Kuzu projection (local exploration only, nodes/edges per brief §6.4) | `wdp/build/kuzu.py`, `build/graph/` (gitignored) | SPEC §8 step 4; brief §6.4 | S | T5.1 |
| T5.6 | Draw audit: FIFA 2026 sequential mechanics (pot order, confederation constraints) encoded from the archived procedure; simulator validated against published rules; uniform-given-constraints comparison | `rules/draw-2026.yaml`, `wdp/build/draw.py` | brief §10 S5, §12.8; M5 box 5 | M | T0.9 (procedure archived) |
| T5.7 | Stats runner: reads PREREGISTRATION.md, computes registered comparisons + aggregates, **refuses anything unregistered**; two-tier scoping with coverage-density threshold; writes site data JSON | `wdp/build/stats.py`, `dist/site-data/*.json` | SPEC §8 step 5; brief §5.1–5.3; M5 box 6 | M | T5.3, T7.1 (skeleton suffices for dev; full run gated on T7.4) |

### M6: Site (week)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T6.1 | Astro scaffold consuming `dist/site-data` + `dist/data` | `site/` | SPEC §1, §8 step 6 | M | T5.7 (shapes only) |
| T6.2 | Incident explorer: every incident expandable to citations (locator + <25-word excerpt), roles, archive links, competing assessments side by side, FIFA PDF link; **publication gate**: zero incidents render with `archive_status != snapshotted` | `site/` | brief §10, §6.3 E4; M6 box 1 | L (2 sessions) | T6.1 |
| T6.3 | Analyses pages (two-tier structure, exposure proxies + denominator caveat inline), draw audit page, methodology page, dataset download page | `site/` | brief §10; M6 box 2 | M | T6.1, T7.3 |
| T6.4 | Pages deploy workflow (build from dist/, no repo commits) + Lighthouse/no-console-error pass | `.github/workflows/pages.yml` | M6 boxes 3–4 (see contradiction C1) | S | T6.2 |

### M7: Methodology + external review (parallel thread from week 1)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T7.1 | PREREGISTRATION.md skeleton committed **week 1** (structure locked, comparisons TBD) | `PREREGISTRATION.md` | brief §5.2, §12.6 | S + Thomas | — |
| T7.2 | Reviewer recruitment — **DORMANT per Thomas 2026-07-17** (see §6 consequence: article blocked until resumed + signed off) | — | brief §2 goal 4, R1 | Human, paused | T7.1 |
| T7.3 | METHODOLOGY.md: attribution rules, coverage-density threshold, refused comparisons, denominator limitation, reviewer named with scope | `METHODOLOGY.md` | brief §10; M7 box 2 | M + Thomas | T5.2 (rules exist) |
| T7.4 | PREREGISTRATION.md finalized + committed **before** the first full-tournament stats commit (git history is the proof) | `PREREGISTRATION.md` | M7 box 1 | Thomas | T7.1 |
| T7.5 | Shadow-mode Tier A precision figure computed from ritual data and published | `wdp/score/`, METHODOLOGY.md | brief §8.1 calibration loop; M7 box 3 | S | T4.9 |

### M8: Launch (days)

| # | Task | Creates / touches | Traces to | Effort | Blocked by |
|---|------|-------------------|-----------|--------|------------|
| T8.1 | Final data pass: all 104 matches verified, coverage density published per match | `data/`, `dist/` | M8 box 1 | Human + pipeline | T4.9, T5.* |
| T8.2 | Article drafted against results (pre-registered inferentials + aggregates only; per-team numbers descriptive with proxies) | Substack (external) | brief §2 goal 2; M8 box 2 | Thomas | T8.1, T7.4, reviewer sign-off |
| T8.3 | Repo public, dataset release tagged, Zenodo DOI minted, challenge issue template live, announcement | `.github/ISSUE_TEMPLATE/challenge.yml`, release tag | M8 boxes 3–4; brief §8.1 reversible approval | S | T8.1, org/registrar (Thomas) |

---

## 3. Test plan

Fixture-driven throughout: the three fixture matches (VAR-heavy group match,
quiet match, extra-time knockout) are the definition of correctness (SPEC §4,
§10). A parser or heuristic is done when goldens pass, not when it looks right.
**M1's fixture raw pages block all of M2's golden authoring — until Thomas
saves them, parser work cannot be accepted, only drafted.**

### Golden files (all hand-verified before first use)

| File | Certifies |
|------|-----------|
| `fixtures/{match_id}/raw/...` | Input corpus, one dir per source, saved by Thomas |
| `fixtures/{match_id}/golden/claims.jsonl` | Parser output, all sources, byte-exact |
| `fixtures/{match_id}/golden/clusters.yaml` | Clustering output incl. VAR-episode merge, writeup lag, stoppage time (A2) |
| `fixtures/{match_id}/golden/incidents.yaml` | Canon output from a recorded decisions file |

### Test files → modules

| Test file | Exercises | Key assertion |
|-----------|-----------|---------------|
| `tests/test_rate_limiter.py` | `wdp/archive/base.py` | ≥1 s spacing per domain enforced under burst; 403 ⇒ no retry (M0 box 5) |
| `tests/test_archive_idempotency.py` | `wdp/archive/store.py` | second run of `wdp archive --match` fetches nothing new (checksummed no-op) |
| `tests/parsers/test_{bbc,guardian,espn,wikipedia,fifa_web,tsdb}.py` | `wdp/parsers/*` | golden claims.jsonl reproduced byte-identically per source subset |
| `tests/test_claim_id.py` | `wdp/models.py` | claim_id stable across re-parses; sensitive to each recipe field (M2 box 2) |
| `tests/test_snapshot_queue.py` | `wdp/archive/snapshot.py` | simulated 503s → `failed` after N retries; `wdp snapshot --retry` recovers; status persisted in claims files (M2 box 3) |
| `tests/test_entities.py` | `wdp/entities.py` | fixture name variants resolve; unknowns yield explicit `unresolved` markers (M1 box 3) |
| `tests/test_cluster.py` | `wdp/cluster/` | golden clusters reproduced; named cases: `45+2` vs `47'`, overturn joining check ≤4 min later, entity-conflict split (M3 box 1) |
| `tests/test_cluster_key.py` | `wdp/cluster/` | cluster_key deterministic across runs and claim orderings (M3 box 2) |
| `tests/test_score.py` | `wdp/score/`, `rules/scoring.yaml` | tier routing; quorum fails without a tier-1/2 source (E7); evidence vector persisted (M3 box 3) |
| `tests/test_coverage_density.py` | `wdp/score/` | density = count of independent VAR attesters per match (M3 box 4) |
| `tests/test_extract_schema.py` | `wdp/extract/draft.py` | schema violation ⇒ retry once ⇒ Tier B (SPEC §3.7) |
| `tests/test_consensus.py` | `wdp/extract/consensus.py` | tolerance rules (minute ±1, exact roles/entities); mismatch flags Tier B |
| `tests/test_canon.py` | `wdp/canon/` | golden incidents.yaml reproduced from fixture decisions; citations reference immutable claims (M4 box 5) |
| `tests/test_review_writes.py` | `wdp/review/` | decisions YAML round-trips; alias fix writes aliases.yaml and re-resolution reflects it (M4 box 3) |
| `tests/test_build_determinism.py` | `wdp/build/` | **`wdp build` twice ⇒ byte-identical `dist/`** (M5 box 1) |
| `tests/test_attribution.py` | `wdp/build/attribution.py` | ruleset_version stamped; rule change ⇒ only derived tables differ (M5 box 2) |
| `tests/test_export_allowlist.py` | `wdp/build/export.py` | **not optional** (SPEC §11): every dist/ parquet column ∈ allowlist; known spine-only columns asserted absent; new unallowlisted column fails the build |
| `tests/test_draw_audit.py` | `wdp/build/draw.py` | simulator validated against the published 2026 procedure in `rules/draw-2026.yaml` (M5 box 5) |
| `tests/test_stats_runner.py` | `wdp/build/stats.py` | comparison absent from PREREGISTRATION.md ⇒ refusal, not silence (M5 box 6); density threshold scoping applied |

### Determinism tests (called out because they gate publication credibility)

1. **claim_id stability** — re-parsing archived raw yields identical IDs
   (`tests/test_claim_id.py`).
2. **cluster_key stability** — independent of claim input order
   (`tests/test_cluster_key.py`).
3. **Byte-identical double build** — the whole-pipeline proof that canonical
   text state fully determines dist/ (`tests/test_build_determinism.py`).
   No timestamps, dict-ordering, or float-formatting drift allowed in exports.

CI: `.github/workflows/ci.yml` runs pytest on every push; commits nothing
(see contradiction C1).

---

## 4. Risk-triggered fallbacks

For each standing risk in MILESTONES, the concrete trigger signal and what
changes in the plan when it fires.

| Risk | Trigger signal | Fallback and plan change |
|------|---------------|--------------------------|
| **M2 parser rabbit hole** | Any single parser exceeds ~1.5 sessions without its golden passing | Downgrade that source: parse only its cleanest entry shapes, drop malformed entries with logged warnings. Coverage loss is absorbed by the remaining attesters; quorum still satisfiable (E7 needs one tier-1/2 source, not all). Golden updated with documented reason (SPEC §5 rule). |
| **M3 clustering rabbit hole** | Clustering exceeds its week timebox, or an edge-case class keeps breaking goldens | Freeze heuristics at the cruder version; widen Tier B so human review absorbs what heuristics miss (MILESTONES standing risk). Plan change: T4.9's ritual budget grows; no downstream schema changes needed because tiers are informational in v1. |
| **M4 review UI slips** | End of UI session 2 (T4.5) without a full approve/reject loop working on a fixture | Cut visual polish and queue niceties; **never cut inline alias-fix or the PDF viewer** (MILESTONES). If FastAPI+HTMX itself is the drag, fall back to Streamlit (SPEC §12 alt 4) accepting worse UX — the decisions-YAML contract is UI-agnostic, so nothing downstream changes. |
| **E6 fails** (neither fdorg nor apifootball yields sub-minute lineup data) | T1.2 spike result | Degrade Tier A spine-consistency check 3 to squad-level membership + teams-match-fixture; affected incidents route Tier B. Shadow-mode only in v1, so no published-data impact — noted in METHODOLOGY.md. |
| **archive.org failures / link rot** | Claims stuck `failed` after `wdp snapshot --retry` cycles | Manual archiving flag per claim (E2); the publication gate (M6 box 1: nothing renders unsnapshotted) holds unconditionally — incidents wait, the site does not bend the rule. |
| **Extractor CLI drift** (codex flags change, subscription rate limits bite) | T4.2 build-time verification fails or backfill extraction stalls | Run single-extractor with all output routed Tier B (consensus gates nothing in v1); pace the backfill. Optional API providers are the paid-tier escape hatch **only if Thomas opts in** — never wired into Actions (zero-cost constraint holds; API keys are optional local config per SPEC §9). |
| **Verification backlog eats the tournament** (brief risk 1) | Backlog burn-down rate after 2 days of ritual implies > 1 week to clear | Prioritize queue by tier (C first) and by match coverage-density (high-signal matches first); accept `disputed`/pending tails on low-density matches at launch — coverage density per match is published either way (M8 box 1 reads "verified", interpreted as: every match reviewed, contested tails allowed to remain `disputed`, which is an honest published state). |
| **Reviewer recruitment fails** (R1) | No committed reviewer by end of M5 | Escalate channels immediately (stats/football-analytics communities); if still none by launch window: ship site + dataset on the date, hold the **article** until sign-off — M8's date governs the launch, R1 governs the article. Flagged for Thomas's decision in §6. |
| **M8 date pressure** | Any milestone slips such that launch window is threatened | Scope bends in reverse priority order (brief §3): site polish → draw-audit *page* (audit data still ships in Parquet) → analyses page richness → explorer niceties. Never cut: archive integrity, publication boundary/allowlist, pre-registration gate, snapshot gate. |

---

## 5. Session sequencing

One Claude Code session each. Every session ends at a verifiable checkpoint —
tests green or an acceptance box checkable — never mid-feature. Thomas-parallel
tasks are listed where they must start, not where they finish.

**Week-1 human track (parallel to S1–S5, starts today):** API keys
(`FOOTBALL_DATA_TOKEN`, `API_FOOTBALL_KEY`, TheSportsDB free key) + raw-archive
path in `.env`; ToS checks (brief §12.3, §12.7); PREREGISTRATION.md skeleton
content (T7.1). GitHub org exists: https://github.com/orgs/WhistleDataProject
(repo `whistle-data-project`, private `wdp-raw-archive` under it).
**Registrar skipped (Thomas, 2026-07-17):** no custom domain in v1; site lives
at the GitHub Pages URL. **Reviewer outreach skipped (Thomas, 2026-07-17):**
T7.2 is dormant — see the M7 consequence note in §6.

| # | Session goal | Entry state | Exit state (checkpoint) |
|---|-------------|-------------|-------------------------|
| S1 | Scaffold + archive core (T0.1–T0.3) | Empty repo, docs only | CLI runs; rate-limiter + idempotency tests green |
| S2 | Spine fetchers + E6 spike (T0.4) | S1; API keys present | Spine JSON written for a real match; E6 answer known (fdorg or apifootball path chosen) |
| S3 | Press fetchers (T0.5) | S2 | bbc/guardian/espn raw archived for a real match |
| S4 | FIFA + wikipedia + tsdb fetchers, CLI wiring (T0.6, T0.7) | S3 | `wdp archive --match` and `--since` work end-to-end; PDFs downloaded with sha256 |
| S5 | Actions workflow + **backfill launch** (T0.8, T0.9) | S4; repo on GitHub | Actions green on schedule committing spine only; backfill running (completes wall-clock) → **M0 acceptance checkable** |
| S6 | Spine normalization + aliases + ER (T1.2–T1.4) | S5; backfill done | Alias table seeded; entity tests green; fixture raws saved by Thomas → **M1 checkable** |
| S7 | Claim model + bbc parser (T2.1, T2.2) | S6; fixtures/raw populated | claim_id tests green; bbc golden drafted |
| S8 | guardian + espn parsers (T2.3, T2.4) | S7 | Both parsers reproduce their golden subsets |
| S9 | wikipedia + fifa_web + tsdb parsers; goldens finalized with Thomas (T2.5–T2.7) | S8 | All six parser tests green against hand-verified goldens |
| S10 | Snapshot queue + full-corpus parse + daily extension (T2.8, T2.9) | S9 | Snapshot tests green; all real matches parsed without crashes → **M2 checkable** |
| S11 | Cluster core (T3.1) | S10 | cluster_key determinism test green; basic clusters form on fixtures |
| S12 | Edge heuristics + golden clusters (T3.2, T3.3) | S11 | `tests/test_cluster.py` green incl. named edge cases |
| S13 | Shadow scorer + coverage density + daily extension (T3.4–T3.6) | S12 | Score/density tests green; evidence vectors persist → **M3 checkable** |
| S14 | Extraction: schema, providers, consensus (T4.1–T4.3) | S13; claude/codex CLIs verified | Schema-valid drafts from both providers on a fixture; consensus diffs reported → M4 box 1 checkable |
| S15 | Review UI 1/3: skeleton + queue (T4.4) | S14 | Queue renders fixture clusters, tier-ordered, quotes + archive links |
| S16 | Review UI 2/3: editor + decisions (T4.5) | S15 | Full approve/reject/dispute loop writes valid decisions YAML |
| S17 | Review UI 3/3: alias fix + PDF + keyboard (T4.6) | S16 | Alias fix round-trip test green; PDF side-by-side; <15 s clean approve |
| S18 | `wdp canon` + golden incidents (T4.7, T4.8) | S17 | Canon test green against golden incidents.yaml → **M4 checkable; DAILY RITUAL STARTS** |
| S19 | DuckDB rebuild + attribution engine (T5.1, T5.2) | S18; ritual running in parallel | Attribution tests green; ruleset_version stamped |
| S20 | Parquet export + allowlist + Kuzu + determinism (T5.3–T5.5) | S19 | **Allowlist test green; double-build byte-identical** |
| S21 | Draw audit + stats runner (T5.6, T5.7) | S20; prereg finalized (T7.4) or skeleton for dev | Draw + stats-refusal tests green → **M5 checkable** |
| S22 | Site 1/2: scaffold + incident explorer (T6.1, T6.2) | S21 | Explorer renders fixture incidents with citations; snapshot gate enforced |
| S23 | Site 2/2: analyses/draw/methodology pages + deploy (T6.3, T6.4; METHODOLOGY.md with Thomas, T7.3) | S22 | Pages deploy green; Lighthouse pass → **M6 checkable**; M7 boxes closing (T7.5 precision figure) |
| S24 | Launch ops (T8.1, T8.3) | S23; ritual complete; reviewer signed | Release tagged, DOI resolves, challenge template live → **M8 checkable** (article T8.2 is Thomas's, outside sessions) |

24 sessions ≈ 5 weeks at focused side-project pace — consistent with the
brief's 4–6 week budget, launch mid-to-late August.

---

## 6. Assumptions and confirmations — SIGNED OFF 2026-07-17

Thomas confirmed all recommended defaults on 2026-07-17: uv + typer, Astro,
FastAPI + HTMX, launch target **Aug 16** (final + 4 weeks, hard once
announced), fixture candidates proposed by Claude post-backfill, reviewer
fallback = ship site + dataset on date and hold the article, three-workflow
CI layout (C1), and disputed tails allowed at launch (A10). The subsections
below are kept as the record of what was decided and why.

### Assumptions (SPEC silent; smallest reasonable choice adopted)

- **A1 — entity-resolution module location:** SPEC §1 lists no module for ER.
  Adopted: `wdp/entities.py` at package root, shared by parsers, cluster,
  score, and review.
- **A2 — golden clusters file:** M3 requires "golden incident clusters" but
  SPEC §1's fixtures tree lists only `claims.jsonl` and `incidents.yaml`.
  Adopted: `fixtures/{match_id}/golden/clusters.yaml` added to the layout.
- **A3 — IncidentDraft schema path:** "strict JSON Schema in repo" (SPEC §3.7)
  without a path. Adopted: `wdp/extract/incident_draft.schema.json`.
- **A4 — model/validation library:** pydantic for Claim/Incident/Draft models
  (`wdp/models.py`); JSON Schema kept as the extraction contract artifact.
- **A5 — cluster/score outputs are derived, not committed:** `data/` has no
  clusters directory and cluster_keys are deterministic, so `wdp daily`'s
  "commit data/ changes" means claims + spine + snapshot statuses only;
  clusters/tiers/density recompute on demand into `build/`.
- **A6 — review UI data source in M4:** brief 9.1 says "against the local
  DuckDB", but the full deterministic rebuild is M5. Adopted: M4 ships a
  minimal DuckDB loader (claims, clusters, spine) that T5.1 extends into the
  full rebuild; UI writes only text state (decisions, aliases) either way.
- **A7 — match list source:** `--since` and backfill enumerate matches from
  the fdorg competition fixtures endpoint (the spine assigns `match_id`, so it
  also defines the match universe).
- **A8 — Actions cron time:** 03:00 UTC daily (quiet hours for source sites);
  trivially changeable.
- **A9 — backfill source viability:** BBC/Guardian live-text pages and ESPN
  commentary JSON for played matches are still online in week 1; the snapshot
  queue then locks them into archive.org. FIFA pages/PDFs are fetched first in
  the backfill order because they are likeliest to vanish.
- **A10 — "all 104 matches verified" (M8 box 1)** is read as: every match
  reviewed through the ritual, with genuinely contested incidents allowed to
  remain `disputed` at launch — an honest published state, per brief §8.1's
  reversible-approval model.

### Contradictions found (not silently resolved)

- **C1 — "Actions runs only `wdp daily`" vs M6 "site builds in Actions,
  deploys to Pages".** Proposed resolution: the constraint governs the *data
  pipeline* — exactly one workflow (`daily.yml`) may commit, and only under
  `data/`. Two additional non-committing workflows exist: `ci.yml` (pytest)
  and `pages.yml` (site deploy from dist/, required by M6 box 3). Extraction,
  review, canon, and build remain local-only.
- **C2 — M0 "Actions commits only spine data" vs SPEC §8 daily committing
  claims.** Resolved as staged evolution: at M0 the workflow runs archive only
  (spine commits); after M2 it adds parse + snapshot (claims commits); after
  M3, cluster. Final state matches SPEC §8 exactly.
- **C3 — brief §8 pipeline places LLM enrichment inside the flow; SPEC §8
  excludes extraction from `wdp daily`.** SPEC overrides: extraction is local.
  No plan impact; noted for completeness.
- **C4 — "launch shortly after the final" vs the 4–6 week build budget.**
  The final is July 19; the build starts July 17. Both cannot hold within
  days. Resolution (signed off): launch target **Aug 16** (final + 4 weeks),
  hard once announced; scope bends per §4 to hold it. Archiving urgency is
  unaffected.

### [CONFIRM] items (all signed off 2026-07-17)

| # | Item | Decision |
|---|------|----------|
| 1 | Python packaging | **uv** ✓ |
| 2 | CLI framework | **typer** ✓ |
| 3 | Site framework | **Astro** ✓ |
| 4 | Review UI stack | **FastAPI + HTMX**, single process, localhost ✓ (Streamlit remains the M4 slip fallback only) |
| 5 | Fixture matches | Claude proposes 3 candidates from archived coverage post-backfill; Thomas approves and saves raw pages ✓ — blocking input for M1/M2 |

Additional decisions signed off:
- **Reviewer-fallback policy** ✓ — ship site + dataset on the Aug 16 date;
  hold the article until reviewer sign-off (R1 governs the article, the date
  governs the launch).
- **C1 workflow layout** ✓ — three workflows: `daily.yml` (sole committer,
  data/ only), `ci.yml` (pytest, no commits), `pages.yml` (deploy from dist/,
  no commits).
- **A10 reading** ✓ — every match goes through the ritual; genuinely
  contested incidents may launch as `disputed`.

### Post-sign-off directives (Thomas, 2026-07-17)

- **GitHub org:** https://github.com/orgs/WhistleDataProject. Public repo
  `whistle-data-project`, private `wdp-raw-archive`, both under the org.
- **Registrar skipped:** no whistledataproject.org in v1; the site ships on
  the GitHub Pages URL. Brief §12.5's "before any public mention" condition
  is satisfied by the org existing.
- **Reviewer outreach skipped:** T7.2 dormant. Consequence, on record: M7's
  "named reviewer" box and R1 sign-off are unattainable while dormant, so
  under the approved fallback the site + dataset launch Aug 16 and **the
  article is blocked indefinitely** until outreach resumes and sign-off
  lands. M7's remaining scope (METHODOLOGY.md, prereg timing proof, shadow
  precision figure) is unaffected and stays in plan.
- **A11 — TheSportsDB env var:** SPEC §9 lists no tsdb key. Adopted:
  `WDP_TSDB_KEY` added to `.env.example`.

---

## Not in plan

Nothing beyond the documents was added. Items that came up during planning and
were excluded because they trace to no SPEC section or MILESTONE criterion:

- Pre-commit hooks / lint tooling beyond pytest (SPEC §10 names pytest only)
- Repo README/branding polish before M8
- Any Actions-side extraction or paid API usage (violates zero-cost + local-only boundaries)
- In-repo analytics or monitoring for the site

Explicitly deferred by the documents (restated, not relitigated): DuckDB-WASM
browser querying, interactive site graph, temporal career edges, auto-approval
activation (Euro 2028), exposure model, Spanish-language attester (stretch:
slots into M2 only if parser work runs ahead of schedule).
