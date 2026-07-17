# Whistle Data Project: Milestones (MILESTONES.md)

Ordered. Each milestone has acceptance criteria; a milestone is done when its
criteria pass, not when its code exists. M0-M2 are urgent (tournament is live);
M3-M5 are the core; M6-M8 close v1. Estimates assume focused side-project pace.

---

## M0: Repo bootstrap + archiver (URGENT, days)

Scope: repo layout per SPEC §1, uv project, typer CLI skeleton, `.env` handling,
`wdp archive` for all sources in SPEC §4, private archive writing, FIFA PDF
download with sha256, GitHub Actions workflow running `wdp archive` daily.

Acceptance:
- [ ] `wdp archive --match <id>` fetches every configured source for that match
      into the private archive; running it twice is a no-op (idempotent, checksummed)
- [ ] `wdp archive --since <date>` covers all WC 2026 matches in range
- [ ] Backfill executed: all played WC 2026 matches archived
- [ ] Actions run green on schedule, committing only spine data
- [ ] Politeness rules verifiably enforced (rate limiter unit test)

## M1: Fixtures + spine + aliases (days)

Scope: Thomas saves raw pages for the 3 chosen fixture matches; spine normalization
(`data/spine/`), alias table seeded from spine, entity resolution functions.

Acceptance:
- [ ] `fixtures/{match}/raw/` populated for 3 matches, all sources
- [ ] Spine JSON contains lineups with substitution minutes for the 3 matches
      (E6 verified here; if fdorg lacks sub minutes, apifootball fallback proven)
- [ ] Name variants from all fixture sources resolve to canonical IDs;
      unresolvable names produce explicit `unresolved` markers, not guesses

## M2: Parsers + claims (week)

Scope: `parse(raw) -> [Claim]` for bbc, guardian, espn, wikipedia, fifa_web, tsdb.
Golden claim files authored (hand-verified) for the 3 fixtures. Snapshot queue
(archive.org, retry, status tracking).

Acceptance:
- [ ] `wdp claims --match <fixture>` reproduces golden claims.jsonl byte-identically
- [ ] claim_ids stable across re-parses (determinism test)
- [ ] Snapshot queue: simulated 503s end in `failed` after N retries, later
      `wdp snapshot --retry` recovers; statuses persisted in claims files
- [ ] All archived real matches parsed without crashes (errors logged, not fatal)

## M3: Clustering + shadow scorer (week, hardest pure-logic milestone)

Scope: clustering per SPEC §5, golden incident clusters for fixtures, certainty
scoring (tiers, informational), coverage-density computation per match.

Acceptance:
- [ ] Fixture claims cluster into golden clusters exactly (VAR episode merging,
      stoppage-time, writeup-lag cases all covered by at least one fixture case)
- [ ] cluster_keys deterministic across runs
- [ ] Tier assignment computed with evidence vector persisted; quorum requires
      one tier-1/2 source (E7)
- [ ] Coverage density emitted per match

## M4: Extraction + review UI (1.5 weeks, top priority per brief 9.1)

Scope: provider abstraction (claude-code, codex-cli, ollama), IncidentDraft schema
validation, consensus comparison, review UI per SPEC §7, decisions YAML writing,
`wdp canon` building canonical incidents from decisions.

Acceptance:
- [ ] `wdp extract --match <fixture>` produces schema-valid drafts from both CLI
      providers; consensus comparison reports field-level diffs
- [ ] Review UI: full loop on a fixture match start to finish; approving a clean
      incident takes under 15 seconds including page load
- [ ] Inline alias fix writes aliases.yaml and re-resolution reflects it
- [ ] FIFA PDF renders side by side
- [ ] `wdp canon` output for fixtures matches golden incidents.yaml
- [ ] DAILY RITUAL LIVE: from this point Thomas reviews real matches daily;
      backlog of already-played matches burned down within one week

## M5: Deterministic build + published data (week)

Scope: DuckDB rebuild, attribution rules engine, Parquet export, Kuzu projection,
draw audit (FIFA 2026 sequential mechanics vs uniform-given-constraints),
pre-registered stats runner reading PREREGISTRATION.md.

Acceptance:
- [ ] `wdp build` twice = byte-identical dist/ (determinism)
- [ ] Attribution table carries ruleset_version; changing a rule and rebuilding
      changes only derived tables
- [ ] Parquet schema documented in dist/data/README, including per-table
      provenance, CC BY 4.0 license file, and the assessments disclaimer
- [ ] Export allowlist test passes: no API-derived spine-only columns in dist/
      (SPEC §11 publication boundary)
- [ ] Draw audit reproduces the constrained-draw distribution; a unit test
      validates the simulator against the published 2026 draw procedure rules
- [ ] Stats runner refuses to compute a comparison absent from PREREGISTRATION.md

## M6: Site (week)

Scope: Astro site on Pages: incident explorer (citations, excerpts <25 words,
assessments side by side, PDF link), analyses pages per two-tier structure,
draw audit page, dataset download, methodology page.

Acceptance:
- [ ] Every incident page renders citations with archive links; zero incidents
      published with archive_status != snapshotted
- [ ] Descriptive tables show exposure proxies and the denominator caveat inline
- [ ] Site builds in Actions from dist/, deploys to Pages
- [ ] Lighthouse: static, no console errors, mobile-usable

## M7: Methodology + external review (parallel from M5)

Scope: PREREGISTRATION.md finalized and committed BEFORE `wdp build` computes
results on the full tournament; METHODOLOGY.md (attribution rules, coverage
thresholds, limitations); external reviewer recruited and sign-off obtained.

Acceptance:
- [ ] Pre-registration commit predates the first full-tournament stats commit
      (git history is the proof)
- [ ] Named reviewer listed in METHODOLOGY.md with scope of review stated
- [ ] Shadow-mode precision figure computed and published

## M8: Launch (days)

Scope: final data pass after the WC final, article drafted against the results,
repo public, Zenodo DOI minted, announcement.

Acceptance:
- [ ] All 104 matches verified, coverage density published per match
- [ ] Article cites only pre-registered inferential results + aggregates;
      per-team numbers appear only as descriptive with proxies
- [ ] Dataset release tagged, DOI resolves
- [ ] Challenge mechanism (GitHub issue template) live from day one

---

## Deferred (explicitly not v1)
DuckDB-WASM browser querying, interactive graph on site, temporal career edges,
Spanish-language attester (stretch: slot into M2 if time allows), auto-approval
activation (Euro 2028), exposure model (open research invitation).

## Standing risks to watch per milestone
- M2/M3: parser or clustering rabbit holes; timebox, fall back to cruder heuristics
  plus more Tier B routing (human review absorbs what heuristics miss)
- M4: if the UI slips, everything slips; cut visual polish, never cut alias-fix
  or the PDF viewer
- M8: the final's date is the deadline; scope bends, the date does not
