# Pre-Registration — Whistle Data Project (WC 2026)

**Document type:** Analysis pre-registration (OSF / clinical-trial style)
**Project:** Whistle Data Project (WDP) — a tournament-scoped football-officiating audit
**Tournament:** FIFA World Cup 2026 (104 matches)
**Author:** Thomas Audunhus (published under own name)
**Methods review:** Open for public and expert critique via the project's public repository and GitHub issues. Review is actively invited but finalization is **not gated** on any external sign-off; the finalized plan stands on its public commit timestamp, the code-enforced comparison firewall (§0 rule 5), and full method transparency. (Adapts brief §2 goal 4 / R1: external scrutiny is preserved as an open invitation rather than a named-reviewer dependency.)
**Version:** 1.0-final
**Status:** Finalized. All §5 estimands, numeric thresholds, and the confirmatory comparison family are locked as of this commit (T7.4). No TBD placeholders remain; any subsequent change is a §9 deviation.
**Created:** 2026-07-17
**Finalized:** 2026-07-18

---

## 0. Immutability statement

This file is **append-only**. Its purpose is scientific: the commit timestamp is
evidence that the analysis plan predates the tournament results it will be applied
to. That evidence is worthless if the plan is silently rewritten after outcomes are
seen.

Rules:

1. The **section structure** in this document is locked as of the first commit and
   is not reorganized.
2. Fixed prose (objectives, posture, what is not claimed, method families) may be
   clarified for readability but not changed in substance.
3. Every **TBD** placeholder is resolved exactly once, in the T7.4 finalization
   commit, which MUST land **before** the first `wdp build` run that computes stats
   over the full tournament. Git history is the proof (MILESTONES M7, PLAN S21).
4. Any change after finalization is a **deviation**: it is added to §9 with a date
   and justification, never applied by editing an earlier section in place.
5. The pre-registered analysis is the analysis that runs. The stats runner
   (`wdp/build/stats.py`, T5.7) **refuses to compute any comparison not registered
   here** — this is enforced in code and tested (`tests/test_stats_runner.py`).

---

## 1. Title, authorship, and scope of this document

- **Title:** Pre-Registration — Whistle Data Project, FIFA World Cup 2026.
- **Authorship:** Thomas Audunhus, sole maintainer; findings published under his own
  name. Methods and data are open for anyone to attack (public repo, GitHub issues).
- **What this document commits:** the hypotheses/research questions, the metrics and
  their definitions, the small set of confirmatory comparisons, the multiple-comparison
  correction, the draw-audit method, the exposure-normalization approach, and the
  exclusion/stopping rules — all **before** results exist.
- **What this document does NOT do:** it does not report results, and it does not fix
  the numeric thresholds or the exact comparison list yet; those are the deferred
  **TBD** items resolved in T7.4.

---

## 2. Background and objective

The Whistle Data Project is an open-source, zero-cost, tournament-scoped audit of
football officiating. It collects structured, source-cited data on VAR interventions,
referee decisions, and draw procedures for FIFA World Cup 2026, and publishes findings
backed by statistics anyone can verify and challenge.

**Objective of the analysis:** to report, with honest uncertainty, tournament-level
descriptions of officiating activity and a small number of pre-registered inferential
tests — within the strict limits of what the data can statistically support.

**This is explicitly NOT a referee-bashing exercise.** The framing is "referee
tendencies with proper uncertainty," never "bias detector." The project commits in
advance to publishing a **null result**: "WC 2026 was officiated fairly, here is the
proof" is a valid and strong outcome, reported with the same prominence as any other.

The primary product is the **verifiable incident archive**; this analysis is built on
top of it and is scoped to what that archive can support.

---

## 3. Hypotheses and research questions

Pre-registered as questions. The **confirmatory** subset (those tested inferentially)
is deliberately small and Tier-1-only; see §5.2. Everything else is **descriptive**
and is reported without inferential claims (§5.1, §8).

- **RQ1 — Aggregate officiating rates.** What are the tournament-aggregate rates of
  the controlled-vocabulary incident types (cards, penalties, VAR checks and
  overturns) across WC 2026? *Descriptive, reported regardless of outcome.*
- **RQ2 — VAR intervention profile.** Over sufficiently-covered matches (§5.4), what
  are the aggregate VAR rates (checks per match, overturn %)? *Descriptive, Tier-2
  scoped.*
- **RQ3 — Referee descriptive tendencies.** How do per-referee decision counts
  distribute once shown alongside exposure proxies (§5.4)? *Descriptive only; never
  presented as bias.*
- **RQ4 — Draw procedure conformity.** Did FIFA's executed 2026 draw conform to a
  uniform-given-constraints model of its own stated sequential mechanics? *See §5.3.*
- **RQ5 — Confirmatory comparisons (Tier-1 only).** Two pre-registered,
  Tier-1-only comparisons, **C1** and **C2**, formally stated with null hypotheses
  and directions in §5.2. Deliberately minimal (hard cap: 4 comparisons).

No predetermined thesis. The data speaks within these pre-registered bounds.

---

## 4. Data and scope

- **Population:** all 104 matches of FIFA World Cup 2026. No match sampling; the
  tournament is the sampling frame for Tier-1 data.
- **Sources:** per the versioned source registry (`rules/sources.yaml`) and brief §7.
  Structured spine (football-data.org, API-Football), FIFA records/PDFs, and
  press-derived VAR attesters (BBC, Guardian, ESPN, Wikipedia; Spanish-language
  attester a stretch goal). Official APIs and press content only; no reverse-engineered
  private APIs.
- **Incident controlled vocabulary:** analysis uses only the `incident_type` values
  fixed in SPEC §3.3 (`goal, card_yellow, card_red, card_second_yellow, substitution,
  penalty_awarded, penalty_scored, penalty_missed, penalty_saved, var_check_penalty,
  var_check_goal, var_check_red, var_check_mistaken_identity,
  var_overturn_penalty_awarded, var_overturn_penalty_rescinded,
  var_overturn_goal_allowed, var_overturn_goal_disallowed, var_overturn_red_issued,
  var_overturn_card_rescinded, var_no_change, offside_flag, other`). No ad-hoc
  categories are introduced at analysis time.
- **Analytical unit:** the canonical **incident** (SPEC §3.4), built from human-approved
  decisions. The analysis runs on **all recorded decisions** within the tier structure
  below (~400+ cards, all penalties, an estimated 150–250 VAR interventions), not on
  the small contested subset.

### 4.1 Two-tier data-quality split (brief §5.1)

The data has two coverage qualities and the analysis respects the difference.

- **Tier 1 — complete-coverage data** (cards, penalties, referee assignments). From
  structured APIs and FIFA records, complete over all 104 matches, no press-selection
  effect. Supports tournament-aggregate rates, referee-level descriptive tendencies,
  and the confirmatory comparisons in §5.2.
- **Tier 2 — press-derived data** (VAR interventions). Subject to language and
  prominence selection effects. Supports the verifiable archive, tournament-aggregate
  VAR rates scoped to sufficiently-covered matches (§5.4), and descriptive exploration
  **only**. It does **not** support cross-team or cross-country inferential comparisons;
  the selection effect is baked into the sampling frame.

### 4.2 Certainty tiers (shadow mode, informational)

Every incident carries a shadow-mode certainty tier (A/B/C) and an evidence vector
(SPEC §3.4, brief §8.1). In v1 these are **informational only** and gate nothing; see
§6. They are not analysis inputs beyond being reported.

---

## 5. Analysis plan

### 5.1 Primary metrics and definitions

Metrics are computed from the published value-add tables (incidents, participants,
citations, attributions, coverage_density) produced by `wdp build`.

Locked metric families (exact estimands, interval methods, and numeric thresholds are
resolved in §5.1–§5.4 and §7 below, finalized in the T7.4 commit):

- **Incident-type rates:** counts and per-match rates per `incident_type`, tournament
  aggregate. *Descriptive.*
- **VAR rates:** VAR checks per match and overturn % (overturns ÷ checks), computed
  **only** over matches meeting the coverage-density threshold (§5.4). *Descriptive,
  Tier-2 scoped.*
- **Referee descriptive tendencies:** per-referee decision counts, always shown
  alongside exposure proxies (§5.4). *Descriptive; never a bias claim.*
- **For/against attribution counts:** per-team / per-player / per-country FAVOURS and
  AGAINST counts, derived by versioned rules (Layer 2, `ruleset_version` stamped),
  published **as descriptive counts with exposure proxies shown alongside**, never as
  evidence of bias (brief §5.2, §5.3, S3).
- **Uncertainty:** 95% confidence intervals and stated limitations accompany every
  reported figure. Interval method is fixed by estimand type: **Wilson score**
  intervals for proportions (e.g. overturn %); **exact Poisson (Garwood)** intervals
  for per-match counts/rates; and **bias-corrected accelerated (BCa) bootstrap**
  (10,000 resamples, resampled at the **match** level, fixed RNG seed recorded in the
  build) for rate ratios and any compound statistic without a clean closed form.

### 5.2 Confirmatory comparisons (few, Tier-1 only)

This is the p-hacking / HARKing firewall. The confirmatory set is deliberately
**small** and drawn **exclusively from Tier-1 complete-coverage data** (§4.1). Tier-2
(VAR) press-derived data is never used for a cross-group inferential comparison.

- **Comparison list (locked — 2 comparisons; hard cap 4):**
  - **C1 — Home/away disciplinary balance.** *Metric (Tier-1):* yellow-card count
    per team-match. *H0:* the designated home team and away team receive equal
    yellow-card rates across the tournament. *Direction:* two-sided. *Test:* Poisson
    rate-ratio (home vs away) with a match random effect; **pre-registered fallback**
    if the mixed model fails to converge is a paired within-match Wilcoxon/sign test
    on (home − away) card counts. Report the rate ratio with its 95% CI (§5.1) and
    the p-value.
  - **C2 — Penalty-award balance by home/away designation.** *Metric (Tier-1):*
    penalties awarded per team-match. *H0:* penalty-award rate is independent of
    home/away designation. *Direction:* two-sided. *Test:* paired within-match
    exact/conditional test (McNemar-style on "home got ≥1 more penalty" vs the
    reverse), or the C1 Poisson rate ratio. Report effect, 95% CI, and p-value.
  - "Home/away designation" is the nominal home side in the fixture record,
    well-defined for all 104 matches (even though only the three hosts play at
    literal home). Both comparisons are Tier-1, symmetric, and pre-specified; no
    Tier-2 VAR/press data enters the confirmatory family.
- **Multiple-comparison correction:** **Holm–Bonferroni**, controlling family-wise
  error at α = 0.05, applied across the entire confirmatory family.
- **Reporting rule:** all registered comparisons are reported **regardless of
  outcome**, including nulls. No comparison is added, dropped, or reframed after
  results are seen; any such change is a §9 deviation.

The stats runner refuses to compute anything not on the finalized list (§0 rule 5).

### 5.3 Draw audit method

A **procedural-uniformity** test, not a "team X got a hard draw" narrative (brief §10,
S5). The executed FIFA 2026 draw is compared against a **uniform-given-constraints**
model of FIFA's own published sequential mechanics (pot order, confederation
constraints), captured into `rules/draw-2026.yaml` from FIFA's pre-tournament
procedure documentation.

- **Reference model:** Monte-Carlo simulation of the constrained sequential draw; the
  simulator is unit-tested against the published 2026 procedure rules (MILESTONES M5).
- **Test statistic and conformity criterion:** the null distribution is
  N = 1,000,000 simulated constrained draws (pot order + confederation constraints
  exactly as published), fixed seed recorded. The test statistic is a single
  **chi-square-style divergence** between observed and simulated-expected placement
  frequencies, `Σ (observed − expected)² / expected`, summed over the
  pre-registered confederation-pairing cells. Conformity is assessed by a **two-sided
  Monte-Carlo p-value** (fraction of simulated draws with divergence ≥ observed); the
  **full null distribution** is reported (histogram + observed marker), not a bare
  pass/fail. The simulator is unit-tested against the published 2026 procedure
  (MILESTONES M5) **before** it produces the null.
- **Claim boundary:** the audit assesses conformity of the **procedure** to its stated
  constraints, not the desirability of any team's outcome.

### 5.4 Coverage density and exposure normalization

- **Coverage density (Tier-2 mitigation, R2):** every match carries a
  coverage-density field = number of independent VAR attesters. Aggregate VAR
  statistics (§5.1, RQ2) are computed **only** over matches with **≥ 3 independent
  attester chains** (independent upstream chains per the evidence vector's
  `independent_chains`, not merely three outlets echoing one feed), and this
  threshold is stated on the methodology page. A **≥2** and **≥4** sensitivity band
  is reported alongside the primary ≥3 so the threshold choice is transparent rather
  than tuned post-hoc. Cross-language-media comparisons are **refused explicitly**
  and never computed.
- **Exposure normalization / the denominator (S3):** a decision "against" a team is
  meaningful only relative to exposure. A full exposure model is **out of scope for
  v1** and stated as such. Therefore descriptive counts are **always** shown with
  exposure proxies, no inferential bias claim is made where the denominator cannot
  support it, and this limitation is stated prominently, not buried. The
  pre-registered proxy set is **fouls committed and fouls suffered** per team-match
  (primary), with **possession share and opponent-box entries/touches** as secondary
  proxies shown when available. This commitment is **conditional on data access:**
  detailed per-match stats (fouls, touches, lineups) are paywall-blocked on the
  current free API tier (E6, `wdp/archive/E6_FINDING.md`). If only a subset of proxies
  is obtainable for WC 2026, the obtainable subset is reported and the analysis states
  prominently which proxies were unavailable and what that costs the interpretation —
  the denominator is **never** silently dropped.

---

## 6. Certainty tiers and shadow-mode scoring (informational in v1)

For WC 2026 the certainty scorer runs in **shadow mode**: every published incident is
**human-approved**, and the tier/evidence vector is recorded but **gates nothing**
(brief §8.1). The extraction-consensus check likewise runs for calibration only and
gates nothing in v1. The measured shadow-mode Tier-A **precision figure** is computed
from the review-ritual data and published (T7.5, METHODOLOGY.md); it is a reported
methodological result, not an input to the analyses in §5. Auto-approval thresholds
are set from this calibration data for a **future** tournament, not this one.

---

## 7. Exclusions and stopping rules

- **Match inclusion:** all 104 WC 2026 matches are in scope for Tier-1 analysis. There
  is no outcome-dependent inclusion.
- **VAR-metric inclusion:** matches below the §5.4 coverage-density threshold are
  excluded from **aggregate VAR statistics only** (not from the archive, and not from
  Tier-1 analysis). Threshold: fewer than **3 independent attester chains** (the §5.4
  coverage-density criterion).
- **Incident-level exclusions:** incidents that never reach approved status
  (`candidate`, `disputed`, `rejected`) are excluded from analysis; disputed incidents
  are shown in the explorer but not aggregated. Correctness assessments are never
  aggregated (§8, SPEC §3.6).
- **Stopping rule:** the analysis is run **once**, on the complete tournament dataset,
  after the final and after data verification is closed. There is no interim peeking
  that feeds back into the comparison set, and no data-dependent stopping — the
  tournament length is fixed at 104 matches. Any re-run after a post-publication data
  correction is logged as a §9 deviation.

---

## 8. What is explicitly NOT claimed

- **Correctness is not a project claim.** Whether a decision was "right" has no
  ground-truth arbiter; FIFA records what was decided, not whether it was correct.
  Correctness is stored only as **attributed assessments** ("source X assessed this as
  incorrect"), displayed side by side, and **never aggregated as if it were data**
  (SPEC §3.6, §11; brief §6.2, R5).
- **Descriptive is not inferential.** All per-team, per-player, and per-country
  for/against numbers are **descriptive counts with exposure proxies**, and are
  **never** presented as evidence of bias (S1–S3).
- **No cross-language / cross-country VAR inference.** Tier-2 press-derived data
  cannot support it and it is refused explicitly (§5.4).
- **No exposure model.** A full exposure/denominator model is out of scope for v1 and
  the limitation is stated prominently, not buried.
- **Assessments disclaimer (SPEC §11):** "Correctness assessments are attributed
  opinions of the cited sources, not claims by the project." This line ships with the
  dataset README and the methodology page.

---

## 9. Deviations log (append-only)

The first row records the one-time T7.4 finalization (resolution of all nine TBD
placeholders); it is explicitly **not** a deviation. No post-finalization deviations
have occurred. Any later change to the finalized plan is recorded below as a dated,
justified entry, and is never applied by editing an earlier section in place (§0).

| Date | Section | Change | Justification |
|------|---------|--------|---------------|
| 2026-07-18 | header · §3 RQ5 · §5.1–§5.4 · §7 | **Finalization (not a deviation):** all nine TBDs resolved once — external-reviewer dependency replaced by an open public-critique invitation; confirmatory family locked to C1+C2 with Holm–Bonferroni (α=0.05); intervals fixed (Wilson / exact Poisson / BCa); draw test fixed (χ²-divergence vs 1e6-sim Monte-Carlo, two-sided MC p); VAR coverage threshold ≥3 independent chains (±sensitivity band); exposure proxies fouls-for/against, conditional on data access. | T7.4 human-gate finalization, landed before the first full-tournament stats commit (MILESTONES M7, PLAN S21). |
