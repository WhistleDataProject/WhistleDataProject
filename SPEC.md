# Whistle Data Project: Implementation Spec (SPEC.md)

Companion to the project brief (v2). The brief is context; this file is instruction.
Decisions marked **[CONFIRM]** are proposed defaults awaiting Thomas's sign-off.
Everything else is decided.

---

## 1. Repo layout

Public repo `whistle-data-project` (monorepo). Private repo `wdp-raw-archive` for scraped press content.

```
whistle-data-project/
  LICENSE                   # MIT (code)
  pyproject.toml            # uv-managed [CONFIRM]
  .env.example
  wdp/                      # Python package, CLI entry `wdp`
    cli.py                  # typer app [CONFIRM]
    archive/                # per-source fetchers
    parsers/                # per-source claim parsers
    cluster/                # claim -> candidate incident
    extract/                # LLM provider abstraction
    score/                  # certainty tiers (shadow mode)
    canon/                  # decisions -> canonical build
    build/                  # duckdb rebuild, parquet, kuzu, stats, site data
    review/                 # local review UI (FastAPI) [CONFIRM]
  data/                     # canonical text state (committed)
    claims/{match_id}/{source_id}.jsonl
    decisions/{match_id}.yaml
    assessments/{match_id}.yaml
    aliases.yaml
    spine/                  # fetched structured data, normalized JSON (committed)
  rules/
    sources.yaml            # source registry
    attribution.yaml        # Layer 2 rules, versioned
    scoring.yaml            # tier thresholds
  fixtures/                 # 3 matches: raw source snapshots + golden outputs
    {match_id}/raw/...      # saved HTML/JSON per source
    {match_id}/golden/claims.jsonl
    {match_id}/golden/incidents.yaml
  dist/                     # build products (committed: parquet + site data JSON)
                            # dist/data/LICENSE = CC BY 4.0 (dataset)
  build/                    # gitignored: wdp.duckdb, kuzu db, site build
  site/                     # Astro [CONFIRM]
  tests/
  PREREGISTRATION.md
  METHODOLOGY.md
```

Private `wdp-raw-archive/`: mirrors `data/claims` tree but stores full raw payloads
(`{match_id}/{source_id}/{timestamp}.html|json`) plus FIFA PDFs. Referenced via
`WDP_RAW_ARCHIVE_PATH`. Never imported by the site build.

Rule: `build/` is always reproducible from `data/` + `rules/` + `dist` inputs.
DuckDB and Kuzu files are never committed.

## 2. Identifiers

- `match_id`: `fd{football-data.org id}` (e.g. `fd419841`). The spine assigns it;
  all other sources map to it via fixture date + team aliases.
- `source_id`: slug from rules/sources.yaml (`bbc`, `guardian`, `espn`, `wikipedia`,
  `fifa_pdf`, `fifa_web`, `fdorg`, `apifootball`, `tsdb`).
- `claim_id`: `clm_` + first 16 hex of sha256(source_id | match_id | minute_raw |
  incident_type | raw_text). Deterministic, stable across re-parses.
- `incident_id`: `inc_{match_id}_{seq:03d}`. `seq` assigned at approval, recorded in
  the decisions file, hence deterministic on rebuild.
- `player_id` / `team_id` / `referee_id`: `p{n}` / `t{n}` / `r{n}`, canonical integers
  minted in `data/aliases.yaml`, seeded from the football-data.org spine.

## 3. Schemas

### 3.1 Minute (used everywhere)

```json
{"period": 1|2|3|4|5, "minute": 45, "added": 2}
```
Periods: 1, 2 = halves; 3, 4 = extra time; 5 = shootout. "45+2" is
{period:1, minute:45, added:2}. Comparison for clustering: same period, and
(minute+added) within tolerance.

### 3.2 Claim (JSONL, immutable after parse)

```json
{
  "claim_id": "clm_ab12cd34ef56ab12",
  "source_id": "guardian",
  "url": "https://...",
  "archived_url": null,
  "archive_status": "pending",       // pending|snapshotted|failed
  "retrieved_at": "2026-07-10T22:14:03Z",
  "match_id": "fd419841",
  "minute": {"period": 2, "minute": 63, "added": 0},
  "incident_type": "var_check_penalty",
  "description": "VAR check for possible penalty, handball by ...",
  "raw_text": "63 min: ...",
  "entities": {"players": ["p1023"], "teams": ["t12"]}   // post alias-resolution, nullable
}
```
Exception to immutability: `archived_url` and `archive_status` are the only
mutable fields (snapshot queue updates them in place).

### 3.3 Controlled vocabularies

`incident_type` (claims and incidents):
```
goal, card_yellow, card_red, card_second_yellow, substitution,
penalty_awarded, penalty_scored, penalty_missed, penalty_saved,
var_check_penalty, var_check_goal, var_check_red, var_check_mistaken_identity,
var_overturn_penalty_awarded, var_overturn_penalty_rescinded,
var_overturn_goal_allowed, var_overturn_goal_disallowed,
var_overturn_red_issued, var_overturn_card_rescinded,
var_no_change, offside_flag, other
```

`role` (participants): `conceded_by, won_by, taker, decision_subject`
`citation.role`: `primary, secondary, additional`
`citation.supports`: `occurrence, attribution`
`referee role`: `main, var, avar, ar1, ar2, fourth`
`incident.status`: `candidate, approved, disputed, rejected`

### 3.4 Incident (canonical, built from decisions)

```yaml
incident_id: inc_fd419841_002
match_id: fd419841
type: var_overturn_penalty_awarded
minute: {period: 2, minute: 63, added: 0}
var_involved: true
on_field_decision: "no penalty"
final_decision: "penalty"
overturned: true
status: approved
approved_by: human            # auto|human
ruleset_version: null         # set on Layer 2 derivation
evidence:
  attestations: 4
  independent_chains: 3
  tier: A                     # shadow-mode result, informational in v1
participants:
  - {role: conceded_by, player: p2201, team: t07, citations: [ct_...]}
  - {role: won_by, player: p1023, team: t12, citations: [ct_...]}
citations:
  - {citation_id: ct_..., claim_id: clm_..., role: primary,
     supports: occurrence, quote_or_locator: "63 min: VAR check ..."}
```

### 3.5 Decisions file (`data/decisions/{match_id}.yaml`, the human record)

Written by the review UI, read by `wdp canon`. One entry per candidate:
```yaml
- cluster_key: "..."          # deterministic cluster fingerprint
  action: approve             # approve|reject|dispute
  incident_seq: 2
  overrides:                  # human fixes to the extracted draft
    participants: [...]
    minute: {...}
  citation_roles: {clm_x: primary, clm_y: secondary}
  note: ""
```

### 3.6 Assessments (`data/assessments/{match_id}.yaml`)

```yaml
- incident_id: inc_fd419841_002
  source_id: espn_var_review
  verdict: incorrect          # correct|incorrect|debatable
  quote_or_locator: "..."
  url: "..."
```
Never aggregated into statistics. Displayed side by side.

### 3.7 IncidentDraft (extraction output, strict JSON Schema in repo)

Fields: match_id, type, minute, on_field_decision, final_decision, overturned,
participants (role/player_name/team_name as strings, resolved to IDs afterward),
confidence_notes. Schema violations = extraction failure, retried once, then Tier B.

## 4. Source ingestion specs

Per source, implement `fetch(match) -> raw` and `parse(raw) -> [Claim]`. Raw payloads
go to the private archive; parsers run against archived raw, never live pages
(re-parseability). Politeness: 1 req/sec/domain, identified user agent, no retries
against 403s.

- **fdorg** (football-data.org): REST, `X-Auth-Token` env. Fixtures, results,
  lineups, referee names. Spine writer: emits `data/spine/{match_id}.json`.
- **apifootball**: REST, key env. Cross-check spine + substitution minutes
  (fallback for E6).
- **fifa_web**: match page HTML, referee crew extraction; PDF links discovered
  and downloaded to private archive with sha256 recorded.
- **bbc / guardian**: live-text HTML. Parse time-stamped entries; claim per entry
  matching incident keywords (VAR, penalty, red, disallowed, etc). Fixture-driven:
  parsers are built against `fixtures/*/raw`, not imagined markup.
- **espn**: commentary JSON endpoint (site.api.espn.com). Structured entries with
  clock + type fields.
- **wikipedia**: match report section of the tournament match page.
- **tsdb**: timeline endpoint, supplementary attester only.

Exact URL patterns per source live in `rules/sources.yaml` (url_pattern field),
resolved with match date/teams/ids. THE FIXTURES DEFINE CORRECTNESS: parsers must
reproduce `fixtures/{match}/golden/claims.jsonl` exactly.

## 5. Clustering contract

Input: all claims for a match. Output: candidate clusters with deterministic
`cluster_key` = sha256 of (match_id, type_group, canonical minute bucket).

Rules:
- Type grouping: var_check_* clusters with its corresponding var_overturn_* and
  var_no_change (one VAR episode = one cluster).
- Minute tolerance: ±2 same period; claims with `added` compare on minute+added.
  VAR writeup lag: a var_overturn claim joins a var_check cluster up to 4 minutes later.
- Entity agreement after alias resolution; conflicting entities split the cluster.
- Golden outputs in fixtures are the acceptance test. Heuristic changes must keep
  goldens green or update them with a documented reason.

## 6. Extraction providers

Interface: `extract(claims_in_cluster, spine_context) -> IncidentDraft`.

- `claude-code`: `claude -p "<prompt>" --output-format json` (headless)
- `codex-cli`: `codex exec --json "<prompt>"` (verify current flags at build time)
- `anthropic-api` / `openai-api`: optional, same contract
- `ollama`: strict-zero fallback

Consensus tolerance (v1, informational only): exact match required on
match_id, type, overturned, participant roles + resolved entities;
minute within ±1; free-text fields ignored. Mismatch = Tier B routing signal.
Config: `WDP_EXTRACTORS=claude-code,codex-cli`.

## 7. Review UI [CONFIRM: FastAPI + HTMX, single process, localhost]

`wdp review` starts it. Requirements (v1, day-one):
- Queue view: clusters ordered by tier (C first), per-cluster claims with quotes,
  source badges, archive links
- Draft editor: type, minute, participants (dropdowns fed by spine lineups)
- Actions: approve / reject / dispute, writing decisions YAML
- Inline alias fix: bind an unresolved name string to a player/team ID
  (writes aliases.yaml)
- Side-by-side FIFA PDF viewer (serve from private archive path)
- Keyboard-first: approve on Enter, next on Tab. Ten seconds per clean incident.

## 8. Build pipeline

`wdp build` (deterministic, idempotent):
1. Rebuild `build/wdp.duckdb` from data/ + rules/
2. Apply attribution.yaml -> favours/against table (ruleset_version stamped)
3. Export `dist/data/*.parquet` (matches, incidents, participants, citations,
   attributions, referees, coverage_density)
4. Kuzu projection to `build/graph/`
5. Stats per PREREGISTRATION.md + draw audit -> `dist/site-data/*.json`
6. `site/` build consumes dist/site-data + dist/data

`wdp daily` (Actions): archive -> parse -> snapshot queue -> cluster -> commit
data/ changes. No extraction, no canon, no build (those are local).

## 9. Environment

```
FOOTBALL_DATA_TOKEN=
API_FOOTBALL_KEY=
WDP_RAW_ARCHIVE_PATH=
WDP_EXTRACTORS=claude-code,codex-cli
WDP_TSDB_KEY=        # optional (TheSportsDB; defaults to the public dev key "123")
GUARDIAN_API_KEY=    # optional (enables the guardian source-id resolver, wdp resolve)
ANTHROPIC_API_KEY=   # optional
OPENAI_API_KEY=      # optional
```
Actions gets only the two data API tokens. Actions commits only under `data/`
(claims, spine) and never touches decisions, aliases, or rules.

## 10. Testing

pytest. Fixture-driven: every parser, the clusterer, and canon build are tested
against `fixtures/` goldens. `wdp build` run twice must be byte-identical
(determinism test). Coverage of the three fixture matches is the definition of
"parser works."

## 11. Licensing (decided)

- **Code:** MIT. `LICENSE` at repo root.
- **Dataset and docs:** CC BY 4.0 (chosen because CC 4.0 explicitly covers the
  EU sui generis database right, applicable in Norway; attribution propagates the
  project name; Zenodo/journalism-standard). `dist/data/LICENSE` + attribution
  line in the dataset README.
- **Publication boundary:** only value-add tables are published under CC BY:
  incidents, participants, citations, attributions, assessments, coverage_density,
  plus minimal match framing (teams, date, stage, referee crew) sourced from
  redistribution-safe origins (openfootball public domain, own FIFA scraping).
  API-derived spine data (football-data.org, API-Football) is internal build
  input only and never exported to dist/. The Parquet exporter enforces this
  with an allowlist; a test asserts no spine-only columns leak.
- **Provenance note:** dataset README carries a per-table provenance table.
- **Assessments disclaimer:** dataset README states: "Correctness assessments
  are attributed opinions of the cited sources, not claims by the project."

## 12. Open decisions for Thomas [CONFIRM block]

1. uv for Python packaging (alt: poetry)
2. typer for CLI (alt: click)
3. Astro for site (alt: static-exported Next.js)
4. FastAPI + HTMX for review UI (alt: Streamlit for speed, worse UX)
5. Fixture matches: propose one group-stage match with heavy VAR activity,
   one quiet match, one knockout with extra time. Thomas picks the three and
   saves the raw pages (the one task only a human with a browser should do).
