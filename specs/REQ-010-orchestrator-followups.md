---
id: REQ-010
title: The orchestrator cleans up after a failed planner, doesn't pay twice for a worker, and the worker rules match it
status: draft
approved_by:
priority: medium
depends_on: [REQ-007]
owns:
  - factory/orchestrate.py
  - tests/test_orchestrate.py
  - CLAUDE.md
  - .claude/agents/worker.md
budget:
  max_usd: 4.00
  max_attempts: 3
risk: high
verify: pytest tests -q
---

## Why
The reviews of REQ-007 (PRs #23, #25, #27 and #29) found gaps that REQ-007
didn't name. Each one either costs money or stops the factory until a person
steps in, although nothing needs a person's decision:
- A planner that fails leaves its branch and folder behind, so every later
  run stops until a person cleans up.
- A run that runs out of budget after the worker opened its PR forgets the PR
  and pays for another worker instead of only a reviewer.
- An unexpected error ends the run with exit 1, which the exit-code table
  doesn't know.
- `CLAUDE.md` and `worker.md` still contain rules from before the
  orchestrator: workers counting attempts, "tests first" while fixing a
  review, rework only "when the prompt gives you its review", and a stale
  local branch used for rework.

## Scope
- The orchestrator removes the plan branch and folder it created when that
  same run ends without a plan PR.
- The orchestrator records a worker's PR before the reviewer's budget check.
- Unexpected errors end the run with exit 4.
- `CLAUDE.md`'s "Budget" section and branch rule, and `worker.md`'s rework
  steps, match how the orchestrator works.

## Out of scope
- Removing task worktrees after a task (still a later spec).
- Anything in `factory/agents.py` (REQ-009).
- Parallel workers (REQ-008).
- Changing `planner.md`, `reviewer.md`, `spec-checker.md` or `REVIEW.md`.
- Deleting anything a different run created.

## Interface
`factory/orchestrate.py`:
- Planning (REQ-007 step 3): if the run created `../wt-REQ-NNN-plan` and
  `req-<nnn>/plan` and then ends without opening a plan PR (the planner's
  result is `ok=False`, it wrote no task file, a budget stop, or a failing
  command before `gh pr create`), it runs `git worktree remove --force
  ../wt-REQ-NNN-plan` and then `git branch -D req-<nnn>/plan`, both in the
  repo root, before exiting. It never removes a plan branch or folder that it
  found at the start of the run (REQ-007 AC-19 still applies). If `git push`
  already succeeded, nothing is removed, and the run prints the branch name.
- Building (REQ-007 step 6): as soon as `gh pr list` finds the worker's PR,
  the state file gets state `review` and the PR URL, before `budget_cap` for
  the reviewer. A budget stop there leaves the task in `review` with its PR,
  so the next run starts only the reviewer.
- An exception other than the orchestrator's own stop, raised during a run
  (including `KeyboardInterrupt`), prints its type and message and ends the
  run with exit 4. The lock and the temporary checkout are still removed.
- REQ-007's AC-13 check allows exactly the two cleanup commands above, for
  the plan folder and branch of the spec under test; every other forbidden
  command stays forbidden.

`CLAUDE.md`, "Budget" section, becomes:
"Each spec has `budget.max_usd` and `budget.max_attempts`. An attempt is one
worker run on one task. The orchestrator counts attempts and spending and
stops a task when either runs out. A person who starts a worker by hand gives
it the attempt number and checks the limit. Don't keep retrying."

`CLAUDE.md`, "Working on a task": the branch sentence becomes "Never reuse an
old branch, except to rework your own open PR when the prompt gives you its
URL." REQ-007's AC-16 test is updated to this sentence.

`.claude/agents/worker.md`:
- Rework mode: after selecting or creating `../wt-<task-id>`, the worker
  always runs `git pull --ff-only` in it, so a stale local branch is brought
  up to date before any edit.
- Step 4 gets: "In rework mode, add or fix tests for the review's findings
  first and check they fail; keep the existing tests passing."

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`. Tests use REQ-007's
fakes; no real git, GitHub CLI or Claude command runs.

- AC-1: No task files, and the planner returns `ok=False` after the plan
  worktree was created: the recorded calls end with `git worktree remove
  --force ../wt-REQ-NNN-plan` then `git branch -D req-<nnn>/plan`, the run
  exits 4, and a second run with the same fixtures runs the planner again
  instead of reporting leftovers.
- AC-2: The planner writes no task file: the same two cleanup calls happen,
  and no commit, push or `gh pr create`; exit 4.
- AC-3: A `git push` that fails during planning: the two cleanup calls happen
  and the run exits 4. A failing `gh pr create` after a successful push: no
  cleanup call, the branch name is printed, exit 4.
- AC-4: A leftover plan branch found at the start of the run (REQ-007 AC-19):
  still exit 4, and no `git worktree remove` or `git branch -D` is recorded.
- AC-5: A worker opens its PR, then less than 0.15 USD is left: the run exits
  3, the state file says `review` with that PR's URL, and the next run with
  enough budget starts a reviewer and no worker.
- AC-6: A fake `run_agent` that raises `RuntimeError("boom")`: the run prints
  `RuntimeError` and `boom`, exits 4, and leaves no lock file and no
  temporary checkout.
- AC-7: REQ-007's AC-13 check fails a test that records `git branch -D` for
  any branch other than the plan branch, or `git worktree remove` of any
  folder other than the plan folder or the run's own temporary checkout.
- AC-8: Checked as text with whitespace collapsed: `CLAUDE.md` contains `The
  orchestrator counts attempts and spending` and `except to rework your own
  open PR when the prompt gives you its URL`, and no longer contains `When
  either runs out, set the task to`. REQ-007's AC-16 test checks the new
  sentence.
- AC-9: Checked as text with whitespace collapsed: `.claude/agents/worker.md`
  contains `git pull --ff-only` in the rework bullet after both the "exists"
  and the "worktree add" cases, and contains `In rework mode, add or fix
  tests for the review's findings`. REQ-007 AC-16's phrases still hold.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI, the real GitHub CLI or real `git`,
  and never reach the network.

## Decisions
- (proposed) A run removes the plan branch and folder it created itself when
  it ends without a plan PR, but never anything it found at the start.
  REQ-007 already allows deleting what a run created in the same run.
  (Claude, for Sam to decide)
- (proposed) A worker's PR is recorded as soon as it's found, so running out
  of budget before the review costs no extra worker run. (Claude, for Sam to
  decide)
- (proposed) Unexpected errors exit 4 ("a person is needed") instead of 1.
  (Claude, for Sam to decide)
- (proposed) `CLAUDE.md` and `worker.md` are brought in line with the
  orchestrator: it counts attempts, rework is allowed whenever the prompt
  gives the PR's URL, the rework branch is always fast-forwarded, and rework
  starts with tests for the review's findings. (Claude, for Sam to decide)

## Open questions
- A task whose reviewer approves with a condition is recorded as
  `needs_human` (REQ-005-T1, 2026-12-29: "APPROVE (a human should confirm the
  AC-1 test passes on Linux before merging)"). `check_merges` only asks GitHub
  about `awaiting_merge` tasks, so after a person met the condition and merged
  the PR, the task stayed `needs_human` and every run exited 4. A person had
  to set the state file to `awaiting_merge` by hand before the run saw the
  merge. Should `check_merges` also check `needs_human` tasks that have a PR
  URL, and count a merged one as done?
- A launch failure costs nothing and starts no agent, but the orchestrator
  counts it as an attempt and logs it as a failed run. Seen 2026-12-29 in
  REQ-005: `claude` wasn't on the PATH, `run_agent` returned `not_found`,
  the cost log got `worker,1,0.0000,false,not_found`, one of the task's
  three attempts was used up, and the task went to `needs_human`; a person
  reset the state file by hand. Should a launch failure (`not_found`, and
  REQ-009's `bad_cwd` and `launch_failed`) stop the run with exit 4 without
  using up an attempt, and should the cost log record it at all? Moved here
  from REQ-009, which only makes sure every launch failure comes back as one
  of those reasons. If REQ-010 relies on `bad_cwd` or `launch_failed`, it
  also needs `REQ-009` in `depends_on`.
