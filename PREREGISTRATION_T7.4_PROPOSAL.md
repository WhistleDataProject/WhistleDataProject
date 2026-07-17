# T7.4 — Proposed finalization of PREREGISTRATION.md (DRAFT, NOT the pre-registration)

> **Status: PROPOSAL for Thomas + the external methodology reviewer.**
> This file is **not** the pre-registration and carries **no** scientific
> weight. It resolves each `TBD` placeholder in `PREREGISTRATION.md` with a
> concrete, defensible, *minimal* recommendation so you can review, edit, and
> then transcribe the agreed values into `PREREGISTRATION.md` yourself in the
> single T7.4 finalization commit. The pre-registration's integrity depends on a
> **human** locking these choices (and a **named** statistician signing off)
> **before** any full-tournament stats commit — an agent must not do that for
> you. Nothing here should be committed into `PREREGISTRATION.md` verbatim
> without your judgement.
>
> Each item below is written so the "Recommended" prose can be lifted directly
> into the matching section, with the rationale and the alternatives-considered
> kept here (not in the prereg) for the audit trail.

Guiding constraints taken from the skeleton (do not violate when finalizing):
- Confirmatory set is **few and Tier-1-only** (cards, penalties, referee
  assignments — complete over all 104 matches). Tier-2 (press-derived VAR) is
  **never** used for a cross-group inferential comparison (§4.1, §5.2).
- Every registered comparison is reported **regardless of outcome**, nulls
  included; the stats runner refuses anything not on the list (§0 rule 5).
- Descriptive ≠ inferential; no bias claims; exposure proxies always shown.

---

## A. External methodology reviewer (§ header line 7, RQ nowhere else)

**Cannot be filled by an agent.** Name the statistician who will sign off, plus
the date they agreed to the finalized plan. This must be a real person who
reviewed §5 before the finalization commit. Leave `1.0-final` unset until they
have.

- **Action for Thomas:** replace `TBD` with `<Name>, <affiliation>` and record
  the sign-off date in §9's first row (as the finalization entry, not a
  deviation).

---

## B. RQ5 + §5.2 — Confirmatory comparison list

The p-hacking firewall. Keep this list **minimal** (recommend **2**, hard cap
**4**). All operate on Tier-1 complete-coverage metrics with the **match** (or
**team-match**) as the unit; none touches VAR/press data.

**Recommended list (2 comparisons):**

- **C1 — Home/away disciplinary balance.** *Metric (Tier-1):* yellow-card count
  per team-match. *H0:* the designated home team and away team receive equal
  yellow-card rates across the tournament. *Direction:* two-sided. *Test:*
  Poisson rate-ratio (home vs away) with a match random effect, or, as the
  pre-registered fallback if the mixed model does not converge, a paired
  within-match sign/Wilcoxon test on (home − away) card counts. Report the rate
  ratio with its 95% CI (§C below) and the p-value.
- **C2 — Penalty-award balance by home/away designation.** *Metric (Tier-1):*
  penalties awarded per team-match. *H0:* penalty-award rate is independent of
  home/away designation. *Direction:* two-sided. *Test:* two-sided
  exact/conditional test on the paired within-match penalty counts (McNemar-style
  on "home got ≥1 more penalty" vs the reverse, or a Poisson rate ratio as in
  C1). Report effect + 95% CI + p-value.

Both are symmetric, pre-specified, and Tier-1. "Home/away designation" = the
nominal home side in the fixture record (well-defined for all 104 matches even
though only the three hosts play at literal home).

**Rationale / alternatives considered (kept out of the prereg):**
- *Why home/away and not per-referee or per-confederation bias?* Per-referee and
  per-confederation contrasts multiply the comparison count and invite HARKing;
  they are already covered **descriptively** by RQ3 with exposure proxies. The
  confirmatory firewall should hold 2–3 pre-specified structural questions, not a
  scan.
- *Why not a red-card comparison?* Red cards are rare (~sparse counts over 104
  matches); the test would be underpowered and unstable. Keep reds descriptive.
- If you want a third, the least-bad addition is **C3 — second-yellow →
  red conversion symmetry** (still Tier-1, still home/away), but I recommend
  stopping at 2 to keep power per comparison and correction mild.

**Multiple-comparison correction (§5.2):** with a family this small, recommend
**Holm–Bonferroni** (controls family-wise error, exact, no independence
assumption, uniformly more powerful than plain Bonferroni). Applied across the
*entire* confirmatory family at α = 0.05.
- *Alternative:* Benjamini–Hochberg FDR — only worth it if the family grows to
  ≥5, which it should not here. Recommend Holm.

---

## C. §5.1 — Uncertainty / interval method

**Recommended:** 95% intervals throughout, method fixed by estimand type:
- **Proportions** (overturn %, share metrics): **Wilson score** interval.
- **Per-match counts / rates**: **exact Poisson (Garwood)** interval on the
  count, converted to a per-match rate.
- **Rate ratios and any derived/compound statistic** without a clean closed
  form: **bias-corrected accelerated (BCa) bootstrap**, 10,000 resamples,
  resampling at the **match** level (the independent unit), fixed RNG seed
  recorded in the build.

*Rationale:* Wilson beats Wald near 0/1 (overturn % can be extreme on small
denominators); exact Poisson is honest for low counts; a match-level bootstrap
respects the dependence of multiple incidents within a match. All three are
standard and defensible to a reviewer.

---

## D. §5.3 — Draw audit test statistic + conformity criterion

Procedural-uniformity test against a Monte-Carlo null of FIFA's stated
constrained sequential draw (`rules/draw-2026.yaml`).

**Recommended:**
- **Null distribution:** N = 1,000,000 simulated constrained draws (pot order +
  confederation constraints exactly as published), fixed seed recorded.
- **Test statistic:** a single **chi-square-style divergence** between observed
  and simulated-expected placement frequencies — for each (team-or-pot × group)
  or (confederation-pairing) cell, `Σ (observed − expected)² / expected`, summing
  over the constraint-relevant cells (the confederation-pairing summary is the
  most interpretable; pre-register exactly which cells).
- **Conformity criterion:** a **two-sided Monte-Carlo p-value** = fraction of
  simulated draws with a divergence ≥ the observed. Report the **full null
  distribution** (histogram + observed marker), not just a pass/fail. Frame the
  result as *conformity of the procedure to its stated constraints*: "the
  executed draw is/ is not unusual under FIFA's own model (MC p = …)." Do **not**
  convert this into a "team X was unlucky" statement.
- Pre-register that the simulator is unit-tested against the published 2026
  procedure (already required, MILESTONES M5) **before** it produces the null.

*Alternative considered:* a per-constraint exact enumeration — infeasible given
the draw's branching; Monte-Carlo at 1e6 gives ample resolution for p ≈ 0.05
boundaries.

---

## E. §5.4 + §7 — Coverage-density threshold (VAR-metric inclusion)

**Recommended:** aggregate VAR statistics computed **only** over matches with
**≥ 3 independent attesters** (independent upstream chains, per the `evidence`
vector's `independent_chains`, not merely 3 sources echoing one feed). Matches
below the threshold stay in the archive and in Tier-1 analysis; they are excluded
from **aggregate VAR rates only**.

*Rationale:* 3 independent chains is the same corroboration bar the shadow scorer
already uses for its stronger tiers; it is the minimum at which an
overturn-percentage denominator is not dominated by a single outlet's editorial
selection. State the threshold on the methodology page.
- *Sensitivity to state, not to negotiate post-hoc:* pre-register that a **≥2**
  and **≥4** sensitivity band will be reported alongside the primary ≥3, so the
  threshold choice is transparent rather than tuned.

---

## F. §5.4 — Exposure proxy set / pairing

**Recommended primary pairing:** **fouls committed** and **fouls suffered** per
team-match, shown alongside every per-team/per-referee disciplinary count. These
are the proxies most directly on the causal path to cards and penalties.
**Secondary (shown when available):** possession share and box entries / touches
in the opponent's box.

**Important data-availability caveat (must be stated in the prereg, not hidden):**
detailed per-match stats (fouls, touches, and even lineups) are **paywall-blocked
on the current free API tier** (E6, `wdp/archive/E6_FINDING.md`;
`data/aliases.yaml` `players: {}`). Pre-register the proxy set as **conditional
on data access**: if only a subset of proxies is obtainable for WC 2026, report
the obtainable subset and state prominently which proxies were unavailable and
what that costs the interpretation — never silently drop the denominator.

*Rationale:* fouls-for/against is the least-bad exposure denominator that is (a)
directly disciplinary-relevant and (b) plausibly obtainable from structured
stats; committing to report availability honestly is what keeps §8's "no exposure
model / limitation stated prominently" promise.

---

## G. Version / status lines to update on finalization

- Line 8 `**Version:** 1.0-skeleton` → `1.0-final` (only after B's reviewer signs
  off).
- Line 9 `**Status:** Structure locked. Specific comparisons … deferred …` →
  a "Finalized; all §5 estimands, thresholds, and the confirmatory family are
  locked as of this commit" statement.
- §9 first table row: record the finalization (date, reviewer, "TBDs resolved")
  — this is the finalization entry, explicitly *not* a deviation.

---

## Checklist of every TBD resolved by this proposal

| # | Location | TBD | Proposal (this doc) |
|---|----------|-----|---------------------|
| 1 | header L7 | external reviewer name | **B** — human, name + sign-off date |
| 2 | RQ5 (§3) | confirmatory comparisons | **B** — C1, C2 (cap 4) |
| 3 | §5.1 | interval method | **C** — Wilson / exact Poisson / BCa bootstrap |
| 4 | §5.2 | comparison list | **B** — same C1, C2 |
| 5 | §5.2 | multiple-comparison correction | **B** — Holm–Bonferroni, α=0.05 |
| 6 | §5.3 | draw test statistic + criterion | **D** — χ²-divergence, 2-sided MC p, 1e6 sims |
| 7 | §5.4 | coverage-density threshold | **E** — ≥3 independent chains (+≥2/≥4 sensitivity) |
| 8 | §5.4 | exposure proxy set | **F** — fouls for/against primary, availability-conditional |
| 9 | §7 | VAR-metric inclusion threshold | **E** — same ≥3 threshold |
