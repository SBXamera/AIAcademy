# Work Factory: rules for agents

This repo is built by several AI agents working in parallel from written
requirements. These rules apply to every agent. Your role-specific instructions
are in `.claude/agents/`.

## Source of truth

- Requirements are in `specs/REQ-*.md`. Work only on specs whose frontmatter
  says `status: approved` or `status: in-progress`. Never change `status` to
  `approved`, and never edit `approved_by`: only a human does that.
- A spec's **Out of scope** list is binding. Don't build it, even when it looks
  helpful.
- Tasks are in `tasks/`. The planner writes them; workers only update a task's
  `status`, `attempts`, `branch` and `## Notes`.

## When something is unclear

Don't guess. Add the question to the spec's `## Open questions` section, set the
spec's `status: blocked`, say so in your final message, and stop.

## Working on a task

- One task = one branch `req-<NNN>/<short-slug>` = one git worktree = one PR.
- Branch from a freshly fetched `main`. Never reuse an old branch, except to rework your own open PR when the prompt gives you its review.
- Change only files listed in the task's `owns`. If you need another file, stop
  and add an open question.
- Run the spec's `verify` command before every commit. Don't commit while it fails.
- Each commit message ends with a trailer naming what it implements:
  `Implements: REQ-007/AC-2`. Keep the `Co-Authored-By` trailer Claude Code adds.
- Test names reference their criterion: `test_ac2_concurrent_claims_one_winner`.

## Never

- Merge into `main`, force-push, rewrite history, or delete branches you didn't create.
- Read, print or commit `.env`, keys or tokens. Code reads secrets from
  environment variables; `.env.example` lists their names.
- Add a dependency that the spec's Constraints don't allow.
- Mark a criterion as met without a test that passes.

## Budget

Each spec has `budget.max_usd` and `budget.max_attempts`. An attempt is one
worker run on one task. When either runs out, set the task to `blocked` with a
note on what failed, and stop. Don't keep retrying.

## Memory

| What | Where |
|---|---|
| Stable project facts every agent needs | this file (keep it short) |
| Why something was decided | `docs/decisions/NNNN-*.md` (append-only) |
| A decision about one spec | that spec's `## Decisions` |
| Long-lived learned facts and gotchas | `memory/` (one fact per file, listed in `memory/INDEX.md`) |
| Handoff for the next agent on a task | the task file's `notes`, deleted when the task is done |

Memory can be out of date. Check a memory against the code before acting on it,
and fix or delete it if it's wrong. Never put secrets or personal data in memory.

## Project facts

<!-- Fill in once the project exists: language and version, how to run all
     tests, how to start the app, anything surprising. -->
- Python 3.11, standard library first.
- Run all tests: `pytest -q`
