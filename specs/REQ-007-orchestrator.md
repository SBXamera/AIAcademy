---
id: REQ-007
title: An orchestrator runs one spec's tasks one at a time, from plan to pull requests awaiting merge
status: draft
approved_by:
priority: high
depends_on: [REQ-004, REQ-006]
owns:
  - factory/orchestrate.py
  - tests/test_orchestrate.py
  - .gitignore
  - CLAUDE.md
  - .claude/agents/worker.md
budget:
  max_usd: 6.00
  max_attempts: 3
risk: high
verify: pytest tests -q
---

## Why
Today a person starts every agent by hand: planner, worker, reviewer, rework,
review again. The orchestrator runs that chain for one spec, one task at a
time, and stops wherever a person decides: approving specs and merging pull
requests. It uses the reader from REQ-004 and the agent runner and cost log
from REQ-006. This is the third of four specs split from the original
orchestrator draft; running several workers at once is REQ-008.

## Scope
- A command, `python -m factory.orchestrate REQ-NNN [--dry-run]`.
- Opening a plan pull request when a spec has no tasks on `main`.
- Building tasks one at a time: worker, reviewer, rework, until each task's
  pull request is approved, blocked, or needs a person.
- A rework mode in `.claude/agents/worker.md`, and the matching exception in
  `CLAUDE.md`'s branch rule.
- Enforcing the spec's `budget.max_usd` through the cost log.

## Out of scope
- Approving specs, merging pull requests, or closing out specs. These stay
  with a person.
- More than one worker at a time, and the claim queue in `factory/queue.py`
  (REQ-008 uses both).
- Removing worktrees after a task (a later spec).
- Running more than one spec per command, or without a person starting it.
- Changing `planner.md`, `reviewer.md`, `spec-checker.md` or `REVIEW.md`.

## Interface

    python -m factory.orchestrate REQ-NNN [--dry-run]

Exit codes, in order of precedence when several apply: 2 the spec can't be
run (file missing, unreadable, or `status` not `approved`/`in-progress`); 3
the budget is used up; 4 a person is needed (plan PR open, any task blocked or
`NEEDS HUMAN`); 0 every task is done or has an approved PR awaiting merge.

Paths and names:
- The repo root is the current directory when the command starts. Specs are
  `specs/<id>-*.md` (exactly one match, else exit 2); tasks are `tasks/`.
- State lives in `.factory/<spec-id>.json` (gitignored), the cost log in
  `logs/costs.csv` (REQ-006), relative to the repo root.
- Each task's branch is chosen by the orchestrator: `req-<nnn>/<task-id in
  lower case>`, for example `req-007/req-007-t1`. The plan branch is
  `req-<nnn>/plan`.
- All external commands (`git`, the GitHub CLI) go through one function,
  `run_command(args: list[str], cwd: Path) -> subprocess.CompletedProcess`,
  in `factory/orchestrate.py`. Agents go through `factory.agents.run_agent`.
  The GitHub CLI is `os.environ.get("FACTORY_GH", "gh")`.

State file `.factory/<spec-id>.json`:
`{"tasks": {"<task-id>": {"attempts": int, "state": str, "pr_url": str,
"verdict": str}}}`, where `state` is one of `building`, `review`,
`awaiting_merge`, `blocked`, `needs_human`. A missing file means no task has
been started. The orchestrator is the only writer.

What one run does (it works until it reaches a gate, then exits):
1. Read the spec (REQ-004). Exit 2 if it can't be run, including when
   `max_usd` isn't a finite number above 0 (`inf` and `nan` are rejected).
2. `git fetch origin`. Read the task files of `origin/main` (by checking out
   `origin/main` into a temporary worktree, or with `git show`).
3. No task files on `origin/main`:
   - If `gh pr list --head req-<nnn>/plan --state open --json url` returns a
     pull request, print its URL and exit 4.
   - Otherwise, create a worktree on a new branch `req-<nnn>/plan` from
     `origin/main`, run the `planner` agent with that worktree as `cwd`, then
     `git add specs tasks`, commit with message `REQ-NNN: plan tasks` and a
     `Co-Authored-By` trailer, push, open a PR with `gh pr create`, print its
     URL and exit 4. If the planner wrote no task file, print its final text
     and exit 4 without committing.
4. Tasks on `origin/main`, in task order. A task is skipped if its task file
   says `done`. Its state in the state file decides the rest:
   - `awaiting_merge`: if `gh pr view <url> --json state` says `MERGED`, it
     counts as done for dependencies; otherwise it stays awaiting merge.
   - `blocked` or `needs_human`: it stays so; the run will exit 4.
   - A task whose task file says `blocked` counts as `blocked`.
   - Otherwise, if every task in its `depends_on` is done or merged, it is
     the next task to build. Only one task is built at a time.
5. Building a task (attempt = state's `attempts` + 1):
   - If attempt > the spec's `max_attempts`: state `blocked`, go on.
   - Run the `worker` agent with the repo root as `cwd`. The prompt names the
     task file, the branch to use, the attempt number, and for attempt 2 and
     later the full text of the last review and the PR URL.
   - Find the PR with `gh pr list --head <branch> --state open --json url`.
     No PR: state `needs_human` with the worker's final text saved, go on.
   - Run the `reviewer` agent with the repo root as `cwd`; the prompt names
     the PR URL, the task file and the spec file. Post the review with
     `gh pr comment <url> --body-file <file>`.
   - The verdict is the last non-empty line of the review, with surrounding
     spaces removed and compared exactly: `APPROVE`, `CHANGES REQUESTED`,
     `NEEDS HUMAN`. Anything else counts as `NEEDS HUMAN`.
   - `APPROVE`: state `awaiting_merge`. `CHANGES REQUESTED`: build the same
     task again (next attempt). `NEEDS HUMAN`: state `needs_human`.
6. Budget: before every agent run, remaining = `max_usd` - `spent_usd` for
   the spec. If remaining < 0.15, no agent starts and the run exits 3 (a turn
   costs about 0.14 USD, so a smaller cap can't complete one). Otherwise the
   cap passed to `run_agent` is the remaining amount. Every run is logged with
   `append_cost`; attempt is the task's attempt for workers and reviewers and
   0 for the planner.
7. An agent run with `ok=False` other than a budget stop: state `needs_human`
   for that task (or exit 4 for the planner). A budget stop
   (`reason="error_max_budget_usd"`): exit 3.
8. At the end, print one line per task: id, state, PR URL.

`--dry-run`: reads only local files (the working tree's spec and tasks, the
state file, the cost log), runs no command, agent or network call, writes no
file, and prints the step it would take next and the remaining budget, with
the line `dry run: GitHub and origin/main were not checked`.

`.claude/agents/worker.md` gets a rework mode: when the prompt gives a review
and a PR URL, the worker reuses that PR's branch in a worktree, addresses the
review, pushes to the same branch, writes the attempt number given in the
prompt into the task file, and doesn't open a new PR. When the prompt names a
branch, the worker uses it. The worker no longer counts attempts itself.

`CLAUDE.md`, "Working on a task": "Never reuse an old branch" gets the
exception "except to rework your own open PR when the prompt gives you its
review".

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`. Tests replace
`run_command` and `factory.agents.run_agent` with fakes that record every call
and return scripted results, so no real git, GitHub CLI or Claude command runs.

- AC-1: A spec with `status: draft`, a spec id with no spec file, and a spec
  with `max_usd: inf` each exit 2 with no recorded command or agent call.
- AC-2: No task files on `origin/main` and no open plan PR: the planner runs
  once in a worktree on `req-<nnn>/plan`; then commit, push and `pr create`
  are called in that order; the URL is printed; exit 4; no worker runs.
- AC-3: No task files and an open plan PR: no agent runs, the PR URL is
  printed, exit 4.
- AC-4: The planner writes no task file: no commit, push or `pr create`; exit 4.
- AC-5: Tasks T1 and T2, T2 depending on T1, T1 approved but not merged: one
  run builds T1 only, and exits 0 with T1 `awaiting_merge` and T2 not started.
  The next run, with T1's PR merged, builds T2.
- AC-6: Reviews ending `CHANGES REQUESTED` with `max_attempts: 3`: the worker
  runs 3 times for the task, the prompts for attempts 2 and 3 contain the
  previous review's text and the PR URL, then the task is `blocked`, exit 4.
- AC-7: A review ending `APPROVE` after a trailing blank line counts as
  `APPROVE`; one ending `Approve.` counts as `NEEDS HUMAN`.
- AC-8: Every agent run produces exactly one `append_cost` row with the spec,
  task, agent and attempt in Interface.
- AC-9: With `max_usd: 1.00` and 0.90 already logged, no agent runs and the
  command exits 3. With 0.40 logged, the next run gets `max_budget_usd=0.60`.
- AC-10: An agent result with `reason="error_max_budget_usd"` ends the run
  with exit 3; one with `reason="timeout"` makes that task `needs_human`.
- AC-11: A worker after which `gh pr list --head <branch>` finds no PR makes
  the task `needs_human` and starts no reviewer.
- AC-12: The state file records attempts across runs: a task with
  `attempts: 2` in it starts its next build as attempt 3.
- AC-13: Across all tests, no recorded call is `gh pr merge`, `git merge`,
  `git push --force`, `git push -f` or `git reset --hard`.
- AC-14: `--dry-run` records no command or agent call, creates no file, and
  prints the `dry run:` line.
- AC-15: `.gitignore` contains a line `.factory/`.
- AC-16: `.claude/agents/worker.md` describes the rework mode and using the
  branch named in the prompt, and `CLAUDE.md` contains the rework exception
  (checked by the test as text).

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI, the real GitHub CLI or real `git`,
  and never reach the network.
- On Windows, the default command `claude` only finds a `claude.exe` on PATH:
  starting a process ignores `.cmd` files, so a CLI installed as `claude.cmd`
  (for example through npm) needs `FACTORY_CLAUDE` set to its full path
  (REQ-006, found in the review of PR #19).

## Decisions
- 2026-12-21: Spec approval and merging stay with a person; a later spec can
  let the factory merge. (Sam, carried over from the original REQ-004)
- 2026-12-21: Runtime state lives in gitignored `.factory/`; task files stay
  the plan. (Sam, carried over from the original REQ-004)
- 2026-12-21: `risk: high`: this code starts paid agents and pushes to
  GitHub. (Sam, carried over from the original REQ-004)
- 2026-12-21: Proposed: one run works until it reaches a gate, instead of
  "one stage per run". The readiness check found that "one stage" didn't fit
  building, reviewing and reworking a task. The gates are unchanged.
  (Claude, for Sam to decide; this changes the wording of Sam's decision 1)
- 2026-12-21: Proposed: the orchestrator, not the worker, counts attempts and
  chooses branch names, so it can find each task's PR with the GitHub CLI.
  (Claude, for Sam to decide)
- 2026-12-21: Proposed: `worker.md` gets a rework mode and `CLAUDE.md` an
  exception to "never reuse an old branch", replacing the instructions a
  person gave by hand during REQ-001 and REQ-002. (Claude, for Sam to decide)
- 2026-12-21: Proposed: the review text is posted as a PR comment, so a
  person sees it before merging. (Claude, for Sam to decide)

- 2026-12-21: Proposed: a budget that isn't a finite number above 0 means the
  spec can't be run. The review of PR #16 found that the REQ-004 reader
  accepts `max_usd: inf`, which would disable the budget check. (Claude, for
  Sam to decide)

## Open questions
