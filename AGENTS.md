# Agent Instructions

This project uses **bd** (beads) for issue tracking. Run `bd prime` for full workflow context.

> **Architecture in one line:** Issues live in a local Dolt database
> (`.beads/dolt/`); cross-machine sync uses `bd dolt push/pull` (a
> git-compatible protocol), stored under `refs/dolt/data` on your git
> remote — separate from `refs/heads/*` where your code lives.
> `.beads/issues.jsonl` is a passive export, not the wire protocol.
>
> See [SYNC_CONCEPTS.md](https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md)
> for the one-screen overview and anti-patterns (don't treat JSONL as the
> source of truth; don't `bd import` during normal operation; don't
> reach for third-party Dolt hosting before trying the default).

## Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work atomically
bd close <id>         # Complete work
bd dolt push          # Push beads data to remote
```

## Orchestrator Playbook (multi-agent sessions)

If you are an orchestrator delegating beads to subagents, read this first — it
captures what the last orchestration session learned.

### Project shape: one long linear pipeline
The `WhistleDataProject-52t` epic is a **strictly sequential** critical path.
Each `S`-numbered task depends on the previous one, so subagents mostly run
one-at-a-time, each branching from the **latest** `main` after the prior merge:

```
S2(52t.1.1) → S3(.1.2) → S4(.1.3) → S5(.1.4) → {S6(.2.2), T1.1(.2.1)}
  → S7(.3.1) → S8(.3.2) → S9(.3.3) → S10(.3.4)
  → S11(.4.1) → S12(.4.2) → S13(.4.3) → S14(.5.1) → ...
```
The only independent branch early on is **M7 docs** (`T7.1`=52t.8.1), which can
run in parallel with the M0 chain. Use `bd show <id>` → DEPENDS ON / BLOCKS to
confirm before dispatching. Closing an issue unblocks the next; verify with
`bd ready`.

### Human / live-data gates (do NOT fake these)
- `T1.1` (52t.2.1) is labeled `human`: "the one task only a human with a browser
  should do" — browser-saving real WC 2026 raw pages into `fixtures/{match}/raw/`.
  An agent can only produce **provisional/synthetic** fixtures; if you do that,
  say so explicitly and leave a note that Thomas must replace them before final
  stats. The whole parser milestone (M2) is gated on real fixtures because
  "THE FIXTURES DEFINE CORRECTNESS" (SPEC §4/§10).
- Fetcher acceptance says "real WC 2026 match." Network + API keys ARE available
  (`.env` has real `FOOTBALL_DATA_TOKEN` + `API_FOOTBALL_KEY`; football-data.org
  competition code is `WC`, returns HTTP 200). Real fetches for the spine are
  genuinely doable; keep them OUT of the pytest suite (tests must pass offline
  with mocked httpx).

### Worktree + bd mechanics (important)
- `bd`/`.beads/` live in the **main** working tree only. `bd` commands do NOT
  work reliably from a `git worktree`. So: the **orchestrator runs all
  `bd update --claim` and `bd close` from the main repo dir**; subagents touch
  code only and must NOT run `bd`, `git worktree`, or `git merge`.
- Per issue: `git worktree add -b wt/<id> <path> main` → dispatch agent to cd
  into `<path>`, implement + commit on `wt/<id>` → orchestrator reviews the diff
  and runs tests → `git merge wt/<id>` from main (fast-forward, chain is linear)
  → `git worktree remove <path> && git branch -d wt/<id>` → `bd close <id>`.
- Tell agents to NOT `git add` `.beads/` or `.env` (avoids merge noise / secret
  leaks).

### Testing gotcha
- A shell hook mangles pytest output ("Pytest: No tests collected" is a false
  negative). Always run tests via **`rtk proxy .venv/bin/python -m pytest tests/ -q`**.

### Subagent stall (intermittent) — detect and re-dispatch
Freshly spawned `general-purpose` subagents occasionally **stall on turn one**:
they return `status=completed` after 6–10s with **0 tool calls**, and the
"result" is not a report but fragments of their own injected context (agent-type
list, skills list, IDE/scratchpad notices, hook strings), sometimes trailing off
with "Let me start by exploring...". Mechanism: the agent emitted a prose-only
first message with no tool call, and the harness treats "stopped without a tool
call" as completion. It's a sampling-level degeneracy (nondeterministic), made
likelier by this session's very large system-reminder blob — not a repo bug.
- **Reliable mitigation (proven):** detect the signature (0 tool uses + result
  that echoes context instead of reporting work) and just **re-dispatch**. The
  worktree is untouched on a stall (`git log`/`git status` unchanged), so a
  retry is clean. Verify the worktree is at the expected HEAD before retrying.
- **Likely-helpful (limited evidence):** open the prompt with an explicit
  imperative — "FIRST ACTION: cd into the worktree and ls to confirm, then
  actually do the work with your tools." The S4/S5 retries used this and
  succeeded, but the stall is nondeterministic so a plain retry may also work;
  treat this as a probable reducer, not a guaranteed fix.
- Always confirm real work landed: check the subagent's report has a real commit
  hash and that `git -C <worktree> log --oneline -1` shows it before merging.

### Conventions to hand every subagent
- Match existing style in `wdp/archive/base.py` + `store.py`: module docstring
  citing the relevant `SPEC.md` section, clean typing, pydantic where useful.
- Deps are locked in `pyproject.toml` (httpx, pydantic, pyyaml, typer,
  python-dotenv); adding one requires editing pyproject + noting it.
- Read `SPEC.md` (identifiers §2, ingestion §4, schemas §3, clustering §5,
  extraction §6, review UI §7, build §8, testing §10, licensing §11) — it is
  "instruction", the brief is "context".

## Non-Interactive Shell Commands

**ALWAYS use non-interactive flags** with file operations to avoid hanging on confirmation prompts.

Shell commands like `cp`, `mv`, and `rm` may be aliased to include `-i` (interactive) mode on some systems, causing the agent to hang indefinitely waiting for y/n input.

**Use these forms instead:**
```bash
# Force overwrite without prompting
cp -f source dest           # NOT: cp source dest
mv -f source dest           # NOT: mv source dest
rm -f file                  # NOT: rm file

# For recursive operations
rm -rf directory            # NOT: rm -r directory
cp -rf source dest          # NOT: cp -r source dest
```

**Other commands that may prompt:**
- `scp` - use `-o BatchMode=yes` for non-interactive
- `ssh` - use `-o BatchMode=yes` to fail instead of prompting
- `apt-get` - use `-y` flag
- `brew` - use `HOMEBREW_NO_AUTO_UPDATE=1` env var

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:6cd5cc61 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->

<!-- BEGIN BEADS CODEX SETUP: generated by bd setup codex -->
## Beads Issue Tracker

Use Beads (`bd`) for durable task tracking in repositories that include it. Use the `beads` skill at `.agents/skills/beads/SKILL.md` (project install) or `~/.agents/skills/beads/SKILL.md` (global install) for Beads workflow guidance, then use the `bd` CLI for issue operations.

### Quick Reference

```bash
bd ready                # Find available work
bd show <id>            # View issue details
bd update <id> --claim  # Claim work
bd close <id>           # Complete work
bd prime                # Refresh Beads context
```

### Rules

- Use `bd` for all task tracking; do not create markdown TODO lists.
- Run `bd prime` when Beads context is missing or stale. Codex 0.129.0+ can load Beads context automatically through native hooks; use `/hooks` to inspect or toggle them.
- Keep persistent project memory in Beads via `bd remember`; do not create ad hoc memory files.

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/SYNC_CONCEPTS.md for details and anti-patterns.
<!-- END BEADS CODEX SETUP -->
