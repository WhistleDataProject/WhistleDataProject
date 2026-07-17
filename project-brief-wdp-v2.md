# Project Brief: Whistle Data Project (v2)

**Status:** Pre-build, decisions locked, revised after adversarial review
**Date:** 2026-07-16
**Owner:** Thomas (published under own name)
**Name:** Whistle Data Project ("WDP" internally, repo slug `whistle-data-project`, target domain whistledataproject.org pending registrar check)
**Changes from v1:** two-tier analysis split, pre-registration, canonical-state-as-text, correctness demoted to assessment, coverage-density scoping, v1 cut list applied. Review findings referenced as (S/M/R/E-numbers).

---

## 1. What this is

The Whistle Data Project is an open source, zero-cost, tournament-scoped football officiating audit. It collects structured, source-cited data on VAR interventions, referee decisions, and draw procedures for major tournaments, starting with FIFA World Cup 2026, and publishes findings backed by honest statistics that anyone can verify and challenge.

**The primary product is the verifiable incident archive.** Analysis is built on top of it, scoped to what the data can statistically support. It is a journalistic tool, not a live stats site. No revenue, no real-time requirement, open by design.

## 2. Goals

1. Build the first structured, verifiable VAR incident dataset for World Cup 2026. No such public dataset exists. This is the flagship deliverable.
2. Publish one credible piece per tournament (Substack, under Thomas's name) built on the two-tier analysis in section 5.1, with all inferential comparisons pre-registered.
3. Commit to publishing the null result. "WC 2026 was officiated fairly, here is the proof" is a valid and strong outcome.
4. Open the methodology to peer review: GitHub issues for ongoing challenge, plus one named external methodology reviewer who signs off on the statistical methods before the article publishes (R1).

## 3. Scope

**In scope (v1):** World Cup 2026, all 104 matches. The verifiable incident archive (priority 1), referee decision data from structured sources (priority 2), draw procedural audit (priority 3).

**Out of scope (v1):** club leagues, live data, revenue features, general-purpose FIFA PDF parsing, in-browser DuckDB-WASM querying (M5, deferred; downloadable Parquet + documented schema ships instead), interactive graph exploration (M5, deferred; Kuzu remains a local exploration tool), temporal PLAYED_FOR/REPRESENTS edges (E8, deferred; irrelevant for a single tournament and sourced from the weakest tier), a full exposure model for decision rates (S3, explicitly out of scope and stated as such on the methodology page).

Future tournaments (Euro 2028, WC 2030) reuse the pipeline; the project stays tournament-focused between events.

**Timeline:** ~4-6 weeks as a focused side project. Source archiving starts immediately. Launch lands shortly after the final. Build priority order: archiving, claims parsing, clustering, **verification UI (top priority, see 9.1)**, canonical store, incident explorer, draw audit, article. Site polish is secondary to the daily pipeline surviving the tournament (M3).

## 4. Audience

Primary: Thomas, football journalists and analysts. Secondary: fans and online debaters, researchers and data people. The site must survive hostile scrutiny; every fact must be clickable down to its sources.

## 5. Editorial and statistical posture

- No predetermined thesis. The data speaks, within pre-registered bounds.
- Findings published under Thomas's name; methods and data open for anyone to attack.
- Confidence intervals and stated limitations everywhere. "Referee tendencies with proper uncertainty," never "bias detector."
- One named external methodology reviewer signs the methods before publication (R1).

### 5.1 Two-tier analysis (S1-S4, R2)

The data has two different coverage qualities, and the analysis respects the difference:

**Tier 1, complete-coverage data (cards, penalties, referee assignments).** Sourced from structured APIs and FIFA records with complete coverage of all 104 matches, no press-selection effect. Supports: tournament-aggregate rates, referee-level descriptive tendencies, and the pre-registered comparisons in 5.2.

**Tier 2, press-derived data (VAR interventions).** Sourced from press coverage, subject to language and prominence selection effects (S4, R2). Supports: the verifiable archive itself, tournament-aggregate VAR rates (overturn %, checks per match) scoped to sufficiently covered matches, and descriptive exploration. Does NOT support cross-team or cross-country inferential comparisons; the selection effect is baked into the sampling frame.

**Coverage density (R2 mitigation):** every match carries a coverage-density field (number of independent VAR attesters). Aggregate VAR statistics are computed only over matches meeting a minimum density, the threshold stated in the methodology. Cross-language-media comparisons are refused explicitly on the methodology page. Adding a Spanish-language attester (Marca or AS) is a stretch goal; the parser architecture makes new attesters cheap.

### 5.2 Pre-registration (S2, R1, R4)

Before any results are computed, a PREREGISTRATION.md in the repo locks:
- The exact comparisons that will be tested inferentially (few, and Tier 1 only)
- The correction method for multiple comparisons
- The aggregate statistics that will be reported regardless of outcome
- What is descriptive-only: all per-team, per-player, per-country for/against numbers are published as descriptive counts with exposure proxies (fouls committed/suffered, box touches from structured stats) shown alongside, and are never presented as evidence of bias (S3)

The commit timestamp is the proof. Deviations require a documented amendment. This converts "one fan decided everything" into "the comparisons were locked before results existed and a named statistician signed the methods."

### 5.3 The denominator, answered honestly (S3)

A decision "against" a team is only meaningful relative to exposure. A full exposure model is out of scope for v1. Therefore: descriptive counts are always shown with exposure proxies from structured stats, no inferential bias claim is made where the denominator cannot support it, and this limitation is stated prominently, not buried.

## 6. Data architecture

### 6.1 Claims vs facts

Sources are never forced into agreement at ingestion. Every parser emits a normalized **claim**: `{claim_id, source, url, retrieved_at, match_ref, minute, incident_type, description, raw_text}`. Claims are immutable observations. A merge step clusters claims (same match, minute window, compatible type) into **candidate incidents** carrying their attestations. Nothing becomes canonical without approval (human in v1; see 8.1).

Clustering tolerates real-world time inconsistency (M2): stoppage-time notation ("45+2"), VAR-delay lag between incident and writeup, and multi-mention interventions are handled by explicit heuristics with test coverage, treated as a first-class engineering problem, not a config value.

### 6.2 Incident model

Incidents are first-class records with type, VAR involvement, on-field decision, final decision, overturned flag, and confirmed/disputed status.

**Participant roles (Layer 1, objective, cited per fact):**
`conceded_by`, `won_by`, `taker`, `decision_subject`. Each links player and team with citation IDs. Layer 1 records **what the referee punished and awarded**, which is objective even when the call itself is disputed (R6). Whether the call was right is never a Layer 1 fact. `conceded_by` strictly means "adjudged by the referee to have committed the act," never narrative causality.

**For/against attribution (Layer 2, computed, never hand-entered):**
`FAVOURS`/`AGAINST` derived from Layer 1 by versioned rules (`ruleset_version` on every derivation), materialized into the canonical store and published Parquet (E3), so published data fully reproduces findings. Disputes about attribution are resolved in a PR-able rules file, not per incident.

**Correctness (demoted from fact to assessment, R5):** whether a decision was correct has no ground-truth arbiter; FIFA records what was decided, not whether it was right. Correctness is stored as **attributed assessments** (`assessment: {source_id, verdict, quote_or_locator}`), displayed as "X assessed this as incorrect," and never aggregated as if it were data. The incident explorer shows competing assessments side by side.

### 6.3 Source, citation, and claim model (E1 fix)

```
source:   id, name, publisher, type, base_trust (1-3), url_pattern, license_notes
claim:    claim_id, source_id, url, archived_url, archive_status
          (pending|snapshotted|failed), retrieved_at, match_ref, minute,
          incident_type, description, raw_text  [immutable after parse]
citation: citation_id, incident_id, claim_id, role (primary|secondary|additional),
          supports (occurrence|attribution), quote_or_locator
          [derived table, created at clustering/approval time]
```

Citations are derived at clustering, referencing both the immutable claim and the incident; claims are never mutated (E1). `supports` is assigned at approval time. Correctness assessments live in their own table (6.2), not in `supports`.

**Archiving (E2 fix):** snapshots via archive.org run as a queued job with retry; `archive_status` tracks state. A completed snapshot is required for **publication**, not ingest. Claims with `archive_status: failed` after retries are flagged for manual archiving before their incident can publish.

**Public quotes (E4 decision):** public citations carry a locator plus a short excerpt (under ~25 words, attributed), standard citation practice. Full passages exist only in the private raw archive.

**Registry policy:** versioned YAML in the repo. **Official APIs and press content only; no reverse-engineered private APIs** (FotMob, Sofascore, and similar excluded).

### 6.4 Storage and graph

**Canonical state is text (E5 fix):** claims (JSONL/Parquet), approval decisions, rules files, and the source registry are the committed artifacts. DuckDB is **rebuilt deterministically** from them and never committed; it is a build product, not a merge target. This makes local and Actions runs genuinely interchangeable with git as the only synchronization. Derived Layer 2 attributions materialize into the published Parquet by construction (E3).

**Graph:** Kuzu projection regenerated from the canonical store, used as a local/contributor exploration tool in v1 (interactive site graph deferred, M5).

**Nodes:** Player, Team, Country, Match, Incident, Referee, Competition, Season, Group.
**Edges:** Player APPEARED_IN Match, Incident INVOLVES Player {role}, Incident OCCURRED_IN Match {minute}, Incident FAVOURS/AGAINST Team (derived), Referee OFFICIATED Match {role: main|VAR|AR|fourth}, Match PART_OF Season PART_OF Competition, Team DRAWN_INTO Group {pot, seed}. Temporal career edges deferred (E8).

**Entity resolution (M1, promoted to first-class):** canonical integer IDs keyed on the football-data.org spine, alias table for name variants. Treated as continuous curation work, not a one-time build: romanization variants, diacritics, and surname collisions across 48 squads generate ongoing queue work, and ER errors corrupt the Tier A entity-agreement check, so the verification UI includes an alias-fix action inline.

## 7. Sources (registry summary)

| Tier | Source | Role |
|---|---|---|
| Authority | FIFA match report PDFs | Archived automatically, parsed on demand only (arbitration for occurrence facts, not correctness) |
| Authority | FIFA.com match pages | Schedule, results, referee crews (scraped from HTML) |
| Spine | football-data.org (free tier) | Primary API: fixtures, results, match IDs |
| Spine | API-Football (free tier) | Cross-check spine |
| Spine | openfootball/worldcup.json | Public domain, redistributable; historical baselines only, not a live spine (lags by design) |
| VAR claims | BBC live text | Primary for occurrence, logs no-change checks |
| VAR claims | Guardian minute-by-minute | Independent second attester |
| VAR claims | ESPN JSON commentary | Structured third attester (Opta-fed, correlation noted) |
| VAR claims | Wikipedia match pages | Fast tertiary attester |
| VAR claims | Marca or AS (stretch) | First non-English attester (R2) |
| Supplement | TheSportsDB (free key) | Timelines, artwork; crowd-sourced, tier 3 max |
| Supplement | FBref / soccerdata | Post-hoc verification; exposure proxies (fouls, box touches) |
| Assessment | Post-match VAR analysis press | Attributed correctness assessments (6.2), never aggregated |

**FIFA PDF policy:** download, checksum, store immutably on publication. No automatic parsing. Parse on demand when attesters disagree, an incident has a single attestation, or a published incident is challenged. Manual extraction records a citation with page locator.

## 8. Pipeline

```
archive raw sources (daily cron, starts NOW)
  -> parse to claims (immutable JSONL)
  -> snapshot queue (archive.org, retry, status-tracked)
  -> cluster to candidate incidents (heuristics + tests, M2)
  -> LLM enrichment (roles, decision structure)
  -> human verification queue (approve / fix / reject / dispute / fix-alias)
  -> canonical text state committed
  -> deterministic DuckDB rebuild
  -> derived for/against (versioned rules) -> published Parquet
  -> Kuzu projection (local exploration)
  -> stats (pre-registered), draw audit, static site build
```

### 8.1 Certainty-routed automation

Certainty is computable when independent sources agree on structured fields. Agreement is computed per field, scored, and incidents are routed into three tiers.

**Tier A, auto-approve.** All checks must pass:

1. *Attestation quorum:* 3+ sources, at least 2 from different upstream data chains, **and at least one tier-1/2 source** (E7; crowd-sourced attesters alone cannot complete a quorum).
2. *Field-level agreement:* match, incident type, minute within ±2 (stoppage-time aware), same entities after alias resolution.
3. *Spine consistency:* claimed player on the pitch that minute (requires sub-minute lineup data, verification in section 12), minute within match, teams match fixture.
4. *Extraction consensus:* two independent extractors (default: Claude Code + Codex CLI locally) produce matching structured outputs under a defined field-level tolerance (M4). Runs in v1 to collect calibration data; **gates nothing in v1**.
5. *Low-risk type:* cards, goals, substitutions, penalties awarded/scored, corroborated by structured APIs.

**Tier B, human queue.** Exactly one soft check failing. The daily review ritual.

**Tier C, mandatory human regardless of score:** anything touching correctness assessments, mistaken-identity incidents, conflicting (not merely thin) sources, VAR checks without a recorded final decision, incidents flagged controversial by any source. Here the disagreement is the data.

**Trust mechanics (R3 revised):**
- Every canonical incident records `approved_by: auto|human`, rule version, and evidence vector (attestation count, agreement scores) **in the published dataset**. The site UI labels incidents "verified" without a machine/human badge; the full provenance is in the data for anyone who looks. Transparency without handing critics a screenshot.
- Approval is reversible: a public challenge action (GitHub issues) demotes any incident to disputed pending review; demotion propagates on the next rebuild.
- *Calibration loop:* for WC 2026 the scorer runs in shadow mode; every published incident is human-approved. The measured Tier A precision figure is published. Auto-approval activates for Euro 2028 with thresholds set from that data; human/machine disagreements become regression tests.

Ceiling: the human gate reduces toward the genuinely contested incidents (~10-20 per tournament) plus Tier B stragglers. Note (S1 clarification): the contested subset is NOT the analytical dataset; the analysis runs on all recorded decisions (~400+ cards, all penalties, 150-250 VAR interventions), within the tier structure of 5.1.

## 9. Tech stack (zero infrastructure cost)

**Principle: local-first, Actions as a thin cron wrapper.** The entire pipeline is a CLI (`wdp archive`, `wdp claims`, `wdp cluster`, `wdp extract`, `wdp review`, `wdp build`) configured via `.env`, runnable anywhere. GitHub Actions schedules `wdp daily` (archive + parse + snapshot) and commits text outputs; extraction and verification run locally. Because canonical state is text and DuckDB is a build product (6.4), local and Actions runs are genuinely interchangeable.

- **Storage:** canonical text state (claims JSONL, decisions, rules, registry) committed; DuckDB rebuilt deterministically, never committed; published Parquet in-repo; Kuzu local projection. Raw scraped press archives stay private (private repo or object storage); everything derived is public.
- **Pipeline:** Python CLI, GitHub Actions daily batch (free tier) as scheduler only.
- **Site:** static site on GitHub Pages. Static-exported Next.js or Astro. v1 ships **downloadable Parquet + documented schema** as the transparency mechanism; DuckDB-WASM in-browser querying is a fast-follow, not v1 (M5).
- **Verification queue (9.1, top build priority, M3):** local UI against the local DuckDB, no server. Must support, from day one of use: clustered claims with quotes and archive links, editable Layer 1 roles, approve/fix/reject/dispute, inline alias fixes (M1), and side-by-side FIFA PDF. Budgeted as a real internal app (a week-plus), because if the daily ritual is miserable, the backlog eats the tournament.
- **LLM extraction:** provider abstraction (`extract(claim) -> IncidentDraft`, strict JSON schema, `extracted_by` recorded). Providers: Claude Code CLI + Codex CLI headless for local runs (existing subscriptions, zero marginal cost, the consensus pair), Anthropic/OpenAI APIs optional for scheduled runs, Ollama for strict zero. `WDP_EXTRACTORS` in `.env`. Subscription CLIs are rate-limited: fine at tournament pace, pace any large backfill.
- **Repo:** GitHub, public. Dataset, rules, registry, methodology, and PREREGISTRATION.md all versioned and PR-able.

## 10. Site features (v1, post-cut)

- Incident explorer: every incident expandable to citations (locator + short excerpt), roles, archive links, competing correctness assessments side by side, and the untouched FIFA PDF
- Analyses per the two-tier structure: pre-registered Tier 1 results, tournament aggregates, descriptive tables with exposure proxies and stated limitations
- Draw audit: procedural uniformity test of FIFA's actual sequential draw mechanics (pot order, confederation constraints) against uniform-given-constraints (S5), not "team X got a hard draw"
- Dataset download: Parquet + schema documentation
- Methodology page: attribution rules, pre-registration link, coverage-density thresholds, the denominator limitation, and named external reviewer, written before results

**Deferred (fast-follow after the article):** DuckDB-WASM in-browser querying, interactive graph exploration.

## 11. Risks

1. **Verification backlog during the tournament (M1-M3).** The new top risk. Mitigation: verification UI is the top build priority; clustering heuristics tested; ER handled inline.
2. **Reputational: descriptive numbers read as bias claims (S1-S3, R4).** Mitigation: two-tier analysis, pre-registration, exposure proxies shown, external reviewer sign-off.
3. **Anglophone selection effect (S4, R2).** Mitigation: coverage-density scoping, refused cross-language comparisons, Spanish attester stretch goal.
4. **LLM misclassification of contested incidents.** Mitigation: Tier C human gate is absolute; shadow mode all of WC 2026.
5. **Link rot / archive.org failures (E2).** Mitigation: status-tracked snapshot queue with retry; snapshot required for publication.
6. **Source ToS gray zones (E4).** Mitigation: private raw archive, public excerpts under ~25 words with attribution, no private APIs.
7. **Sole-maintainer chain of custody (R1).** Mitigation: pre-registration + named external methodology reviewer; full provenance in published data.

## 12. Immediate actions (this week, before app code)

1. Start the daily archiving cron: FIFA match pages and PDFs, BBC/Guardian live texts, ESPN commentary JSON for all remaining WC 2026 matches.
2. Verify football-data.org free tier returns populated referee fields **and sub-minute lineup/substitution data** for WC 2026 (E6; Tier A check 3 depends on it, with API-Football as fallback).
3. Check TheSportsDB terms for redistribution of derived data.
4. Backfill archive: group stage and knockout matches already played.
5. Register whistledataproject.org and create the `whistle-data-project` GitHub org/repo before any public mention.
6. Draft PREREGISTRATION.md skeleton (comparisons TBD but structure committed) and start recruiting the external methodology reviewer via the repo and stats-minded football analytics communities.
7. Licensing decided: MIT (code), CC BY 4.0 (dataset/docs). Publication boundary: only value-add tables exported; API-derived spine data stays internal (see SPEC §11). Verify football-data.org and API-Football ToS align with this boundary.
8. Capture FIFA's published 2026 draw procedure (pot assignments, confederation constraints, sequential mechanics) into the archive now; it feeds `rules/draw-2026.yaml` and FIFA's procedural pages tend to vanish post-tournament.
