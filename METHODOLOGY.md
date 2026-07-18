# Methodology

*Whistle Data Project — WC 2026 officiating audit. Public methodology page (M7).*

This document states how the Whistle Data Project turns press reporting and public
match records into the published dataset, what the numbers mean, and — as
importantly — what they **do not** mean. It is the human-readable companion to the
machine-checked pre-registration ([`PREREGISTRATION.md`](PREREGISTRATION.md)) and the
build/licensing spec ([`SPEC.md`](SPEC.md)); where they disagree, the
pre-registration governs the analysis and the spec governs the build. Co-authored
with Thomas Audunhus.

---

## 1. Scope

- **Tournament-scoped.** The unit of study is the 2026 FIFA World Cup: a fixed,
  outcome-independent frame of **104 matches**. There is no sampling of matches and
  no outcome-dependent inclusion (`PREREGISTRATION.md` §7).
- **An audit of what was decided, and of how it was reported — not of what was
  "correct."** The project records officiating *decisions* (goals, penalties, cards,
  VAR interventions and their outcomes) and the *attributed opinions* of sources
  about them. It does not adjudicate correctness; there is no ground-truth arbiter
  for whether a decision was right (§9 below).

---

## 2. Evidence model: two tiers

Every published figure is scoped to the tier of evidence that can support it
(`PREREGISTRATION.md` §4).

- **Tier 1 — complete-coverage records.** Facts present for all 104 matches from
  redistribution-safe public records: teams, date, stage, referee crew, and the
  match-level disciplinary/penalty framing used in the confirmatory comparisons.
  Tier 1 supports the small confirmatory set (§8).
- **Tier 2 — press-derived data.** VAR interventions and incident detail reconstructed
  from multiple independent press sources. Tier 2 is subject to **language and
  prominence selection effects**: a decision is in the dataset because outlets wrote
  about it. Tier 2 supports the verifiable archive, coverage-scoped aggregate VAR
  rates (§6), and **descriptive exploration only** — never a cross-group inferential
  claim, because the selection effect is baked into the sampling frame.

---

## 3. From claims to canonical incidents

The pipeline is deterministic and rebuildable from committed text artifacts
(`SPEC.md` §8):

1. **Claims.** Each source's archived report for a match is parsed into atomic
   *claims* (one asserted incident each), with the quote/locator and an archived-URL
   citation preserved.
2. **Clustering + shadow certainty tier.** Claims that describe the same real-world
   incident are clustered (`SPEC.md` §5). Every cluster carries a shadow-mode
   **certainty tier (A/B/C)** and an evidence vector (attestations, independent
   chains, field agreement). **In v1 the tier is informational and gates nothing**
   (`PREREGISTRATION.md` §4.2, §6): it is recorded and reported but is not an analysis
   input. The measured shadow-mode Tier-A **precision figure** is published as a
   methodological result (T7.5), not used to admit or exclude any incident.
3. **Human-approved canonical incidents.** A human reviews each candidate cluster
   through the review UI and approves, disputes, or rejects it. **Only
   human-approved incidents are canonical** and enter analysis; `candidate`,
   `disputed`, and `rejected` incidents are shown in the explorer but never
   aggregated (`PREREGISTRATION.md` §7).

---

## 4. For / against attribution (versioned rules)

Per-team, per-player and per-country **FAVOURS / AGAINST** counts are **computed**,
never hand-entered (`SPEC.md` §8 step 2; brief §6.2 / E3). A canonical incident is
mapped to zero or more `(team, direction)` rows by the versioned ruleset in
[`rules/attribution.yaml`](rules/attribution.yaml), and every derived row is stamped
with the `ruleset_version` that produced it (current: `2026.1.0`).

The rule families, in plain terms:

- **Goals** — favour the scoring side, against its opponent.
- **Penalties (awarded / converted)** — favour the taking side, against the side that
  conceded / its opponent.
- **Cards (yellow, second yellow, red)** — against the carded player's team, favouring
  its opponent.
- **VAR overturns** — attribution follows the *changed* outcome: a penalty granted on
  review favours the awarded side and is against its opponent; a penalty rescinded
  reverses that; a goal allowed favours the scorer, a goal disallowed is against them;
  a red issued is against the carded side, a card rescinded favours it.
- **Intentionally neutral (no attribution) in v1** — pure VAR checks with no outcome
  change, offside flags, substitutions, missed/saved penalties, mistaken-identity
  checks, and `other`. Attributing these would overclaim.

**Why a versioned file.** Attribution is a matter of judgement, so it is made
*inspectable and contestable*: a dispute about how an incident type should be
attributed is resolved by editing `rules/attribution.yaml` in a pull request and
bumping `ruleset_version` — not by hand-editing per-incident data. Because the rules
feed only the derived `attributions` table, changing a rule and rebuilding changes
**only** that table and leaves every fact table byte-for-byte identical
(`tests/test_attribution.py`). Any published finding therefore reproduces exactly from
a stated `ruleset_version`.

**These counts are descriptive.** For/against numbers are always published *with
exposure proxies shown alongside* and are **never** presented as evidence of bias
(§7 below; `PREREGISTRATION.md` §5.1, §8).

---

## 5. Coverage density and the VAR-metric threshold

Tier-2 VAR reporting is uneven across matches, so aggregate VAR statistics are scoped
by coverage (`PREREGISTRATION.md` §5.4, §7; brief §5.1 R2):

- Every match publishes a **coverage-density** field = the number of **independent
  attester chains** (independent upstream chains per the evidence vector, *not* three
  outlets echoing one feed).
- Aggregate VAR statistics (checks per match, overturn %) are computed **only over
  matches with ≥ 3 independent attester chains.** This threshold is stated here on the
  methodology page, and a **≥ 2 / ≥ 4 sensitivity band** is reported alongside the
  primary ≥ 3 cut so the threshold choice is transparent rather than tuned post-hoc.
- Matches below the threshold are excluded from **aggregate VAR statistics only** —
  never from the archive, and never from Tier-1 analysis.

---

## 6. Refused comparisons (stated up front)

Some comparisons the data *cannot* support are **refused explicitly** and never
computed — the stats runner refuses to emit them (`PREREGISTRATION.md` §5.4, §8; the
designated enforcing artifact is the stats runner `wdp/build/stats.py`, T5.7):

- **No cross-language / cross-country VAR inference.** Tier-2 press coverage varies by
  language and market; a "country A's VAR calls vs country B's" comparison would
  measure the press, not the officiating. It is refused, not silently omitted.
- **No inferential bias claim from descriptive counts** where the denominator cannot
  support it (§7).

---

## 7. The denominator (exposure) — a prominent limitation

**A decision "against" a team is only meaningful relative to how exposed that team was
to such decisions.** A team that commits more fouls will, all else equal, receive more
cards; that is exposure, not bias.

- **A full exposure/denominator model is out of scope for v1**, and this is stated
  prominently rather than buried (`PREREGISTRATION.md` §5.4, §8).
- Descriptive counts are therefore **always** shown with **exposure proxies** —
  pre-registered as **fouls committed and fouls suffered** per team-match (primary),
  with possession share and opponent-box entries/touches as secondary proxies when
  available.
- This commitment is **conditional on data access.** Detailed per-match stats (fouls,
  touches, lineups) are paywall-blocked on the current free API tier
  (`wdp/archive/E6_FINDING.md`). If only a subset of proxies is obtainable for WC 2026,
  the obtainable subset is reported and the analysis states prominently which proxies
  were unavailable and what that costs the interpretation. **The denominator is never
  silently dropped.**

---

## 8. Confirmatory firewall

To prevent p-hacking / HARKing, the confirmatory (inferential) set is deliberately
tiny, Tier-1 only, and locked before results are seen (`PREREGISTRATION.md` §5.2):

- **Two confirmatory comparisons (hard cap 4):** C1 — home/away disciplinary
  (yellow-card) balance; C2 — penalty-award balance by home/away designation. Both are
  symmetric, pre-specified, and use only Tier-1 data.
- **Uncertainty** accompanies every figure: Wilson intervals for proportions, exact
  Poisson (Garwood) for per-match counts/rates, BCa bootstrap (match-level resampling,
  fixed seed) for compound statistics. Multiple comparisons are corrected with
  **Holm–Bonferroni** at family-wise α = 0.05.
- **All registered comparisons are reported regardless of outcome, including nulls.**
  Nothing is added, dropped, or reframed after results are seen; the stats runner
  **refuses to compute anything not on the finalized list.** The draw audit (§5.3 of
  the pre-registration) is a procedural-uniformity test, not a "team X got a hard
  draw" narrative.

---

## 9. What is explicitly NOT claimed

- **Correctness is not a project claim.** FIFA records what was decided, not whether it
  was correct. Correctness lives only as **attributed assessments** ("source X assessed
  this as incorrect"), displayed side by side and **never aggregated as if it were
  data** (`SPEC.md` §3.6, §11).
- **Descriptive ≠ inferential.** All per-team / per-player / per-country for-and-against
  numbers are descriptive counts with exposure proxies, never evidence of bias.
- **Assessments disclaimer** (ships verbatim with the dataset README and this page,
  `SPEC.md` §11):
  > Correctness assessments are attributed opinions of the cited sources, not claims by
  > the project.

---

## 10. External critique and reviewer status

- **Open public critique (the finalized model).** The methods are open for public and
  expert critique via the project's public repository and GitHub issues. Review is
  actively invited, but finalization of the analysis plan is **not gated** on any
  external sign-off; the finalized pre-registration stands on its public commit
  timestamp, the code-enforced comparison firewall (§8), and full method transparency
  (`PREREGISTRATION.md` §7 finalization, 2026-07-18).
- **Named-reviewer recruitment is DORMANT.** Recruiting a named external reviewer
  (task T7.2) is paused (Thomas, 2026-07-17). While it is dormant, the "named reviewer"
  milestone box is intentionally unfilled. This section will be updated with the
  reviewer's name and review scope **if and when T7.2 resumes.**
- **What the dormancy gates.** The **site and dataset** ship on the launch date
  regardless; only the **written article** is held until reviewer sign-off, if
  recruitment resumes (the launch date governs the release; reviewer sign-off governs
  the article — `PREREGISTRATION.md` deviations log; PLAN R1).

---

## 11. Reproducibility and licensing

- **Deterministic build.** `wdp build` rebuilds the entire store from committed text
  artifacts (`data/` + `rules/`) as a pure function of its inputs; running it twice
  produces a **byte-identical** published `dist/` (`tests/test_build_determinism.py`).
  DuckDB and Kuzu files are build products and are never committed.
- **Publication boundary.** Only value-add tables (incidents, participants, citations,
  attributions, assessments, coverage_density) plus minimal match framing (teams, date,
  stage, referee crew) are published. API-derived spine data is internal build input
  and never reaches `dist/`; an allowlist enforces this and a test asserts no spine
  column leaks (`SPEC.md` §11; `tests/test_export_allowlist.py`).
- **Licensing.** Code: MIT. Dataset and docs: **CC BY 4.0** (`dist/data/LICENSE`), with
  a per-table provenance table in the dataset README.

---

## References

- [`PREREGISTRATION.md`](PREREGISTRATION.md) — the machine-checked analysis plan
  (estimands, tests, intervals, exclusions, deviations log).
- [`SPEC.md`](SPEC.md) — identifiers, ingestion, schemas, build pipeline, licensing.
- [`rules/attribution.yaml`](rules/attribution.yaml) — the versioned FAVOURS/AGAINST
  ruleset (`ruleset_version` stamped on every derived row).
