---
id: REQ-007
title: An orchestrator runs one spec's tasks one at a time, from plan to pull requests awaiting merge
status: done
approved_by: Sam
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
- A `--retry` option; a person continues a stuck task by editing the state
  file.
- Deleting branches, worktrees or locks left by an earlier run; the
  orchestrator tells the person instead.

## Interface

    python -m factory.orchestrate REQ-NNN [--dry-run]

Exit codes, in order of precedence when several apply (a lock held by
another run is checked first and exits 4 at once, outside this order):
- 2: the spec can't be run: the id isn't `REQ-` and three digits; the spec
  file is missing, ambiguous or unreadable; its `status` isn't `approved` or
  `in-progress`; its `max_usd` isn't a finite number above 0; or a task file,
  the state file or the cost log can't be read (`ValueError` from REQ-004 or
  REQ-006, or invalid JSON).
- 3: the budget is used up.
- 4: a person is needed: a plan PR is open, any task is `blocked` or
  `needs_human`, an external command failed, something from an earlier run is
  in the way (step 3), or another run holds the lock.
- 0: otherwise: no task is `blocked` or `needs_human`; tasks still waiting on
  a merge are fine.

Paths and names:
- The repo root is the current directory when the command starts. Specs are
  `specs/<id>-*.md` (exactly one match, else exit 2); tasks are `tasks/`.
- State lives in `.factory/<spec-id>.json`, review and worker texts in
  `.factory/<spec-id>/`, the lock in `.factory/<spec-id>.lock` (all
  gitignored), the cost log in `logs/costs.csv` (REQ-006), relative to the
  repo root.
- Each task's branch is chosen by the orchestrator: `req-<nnn>/<task-id in
  lower case>`, for example `req-007/req-007-t1`. The plan branch is
  `req-<nnn>/plan` and its worktree `../wt-REQ-NNN-plan`.
- All external commands (`git`, the GitHub CLI) go through one function,
  `run_command(args: list[str], cwd: Path) -> subprocess.CompletedProcess`,
  in `factory/orchestrate.py`. Agents go through `factory.agents.run_agent`.
  The GitHub CLI is `os.environ.get("FACTORY_GH", "gh")`.
- A command that exits non-zero prints its command line and error output and
  ends the run with exit 4, except a command whose exit code is the answer to
  a check (for example whether a branch exists).
- The orchestrator never changes the checkout in the repo root, never deletes
  a branch, a worktree or a lock it didn't create in the same run, and never
  merges.

State file `.factory/<spec-id>.json`:
`{"tasks": {"<task-id>": {"attempts": int, "state": str, "pr_url": str,
"verdict": str, "review_file": str}}}`, where `state` is one of `building`,
`review`, `awaiting_merge`, `blocked`, `needs_human`; `verdict` is
`APPROVE`, `CHANGES REQUESTED` or `NEEDS HUMAN`, written right after a review
is read, and `""` until then; and `review_file` is the path of the latest
review, or `""`. A missing file means no task has been
started. The orchestrator is the only program that writes it; a person may
edit it (see "Continuing a stuck task").

What one run does (it works until it reaches a gate, then exits):
1. Check the id's form (exit 2). Create the lock with `O_CREAT | O_EXCL`; if
   it exists, print that another run may be going and that the person can
   delete the lock if not, and exit 4 without touching it. A lock this run
   created is removed when the run ends, whatever the exit code.
2. `git fetch origin`, then check out `origin/main` into a temporary folder
   (`tempfile.mkdtemp()`, `git worktree add --detach <folder> origin/main`),
   removed when the run ends. Read the spec (REQ-004 `read_spec`) and the
   tasks (`read_task_files`) from that folder, not from the repo root, so an
   out-of-date checkout doesn't matter. Exit 2 as listed above.
3. No task files on `origin/main`:
   - If `gh pr list --head req-<nnn>/plan --state open --json url` returns a
     pull request, print its URL and exit 4.
   - If a local branch `req-<nnn>/plan` or the folder `../wt-REQ-NNN-plan`
     already exists, print both names and the commands a person can use to
     remove them, and exit 4 without deleting anything.
   - Otherwise, create the worktree `../wt-REQ-NNN-plan` on a new branch
     `req-<nnn>/plan` from `origin/main`, run the `planner` agent with that
     worktree as `cwd` and a prompt naming the spec id and spec file, then `git add specs tasks`, commit with message
     `REQ-NNN: plan tasks` and a `Co-Authored-By` trailer, push, open a PR
     with `gh pr create`, print its URL and exit 4. If the planner wrote no
     task file, print its final text and exit 4 without committing. (An
     `in-progress` spec with no tasks ends here: `planner.md` stops unless
     the spec is `approved`.)
4. Tasks on `origin/main`. A task counts as done if its task file says
   `done`, or its state is `awaiting_merge` and `gh pr view <url> --json
   state` says `MERGED`. A task whose task file says `blocked` counts as
   `blocked`, unless the state file says `building` for it (a person
   continuing the task; the state file wins). For `awaiting_merge` with
   `CLOSED`, the state becomes
   `needs_human`.
5. The run then builds, one at a time and in task order, every task that is
   ready: not done, not `awaiting_merge`, `blocked` or `needs_human`, and
   every task in its `depends_on` done. After each task it looks again; a
   task whose dependency was only just approved is not ready, because
   approved isn't merged. A `blocked` or `needs_human` task doesn't stop the
   others.
6. Building a task:
   - State `review` with an open PR on the task's branch and a saved review
     (`verdict` set and `review_file` exists): no agent runs; the saved
     review is posted with `gh pr comment` and its verdict is acted on (a run
     that stopped after saving the review but before posting it). State
     `review` with an open PR and no saved review: only the reviewer runs (a
     run that stopped between worker and reviewer). State `review` without an
     open PR: `needs_human`.
   - Otherwise attempt = `attempts` + 1. If attempt > `max_attempts`: state
     `blocked`, go on. Else do the budget check (step 7); only if the worker
     is going to start, write `attempts` = attempt and state `building` to
     the state file, then run the `worker` agent with the repo root as
     `cwd`. The prompt names the task file and spec file (to be read from
     `origin/main`), the branch, the attempt number, each dependency whose
     PR is merged but whose task file isn't `done` yet, and, if an open PR
     exists on the branch, its URL (rework mode) with the text of
     `review_file`; if `review_file` is `""` or the file is missing, the
     prompt says no review exists yet and the worker works from the PR and
     the task file.
   - Find the PR with `gh pr list --head <branch> --state open --json url`.
     No PR: state `needs_human`, the worker's final text saved to
     `.factory/<spec-id>/<task-id>-worker-<attempt>.md`, go on.
   - Write state `review` and the PR URL. Run the `reviewer` agent with the
     repo root as `cwd`; the prompt names the PR URL, the task file and the
     spec file. Save its text to
     `.factory/<spec-id>/<task-id>-review-<attempt>.md`, record it as
     `review_file`, and post it with `gh pr comment <url> --body-file <that
     file>`.
   - The verdict is the last non-empty line of the review, with surrounding
     spaces removed and compared exactly: `APPROVE`, `CHANGES REQUESTED`,
     `NEEDS HUMAN`. Anything else counts as `NEEDS HUMAN`.
   - `APPROVE`: state `awaiting_merge`. `CHANGES REQUESTED`: state
     `building` at once (so a run that stops here reworks next time instead
     of reviewing again), then build the same task again (next attempt).
     `NEEDS HUMAN`: state `needs_human`.
7. Budget: before every agent run, remaining = `max_usd` - `spent_usd` for
   the spec, computed as `Decimal(str(max_usd)) - Decimal(str(spent))` and
   rounded down to whole cents (`ROUND_DOWN`), so 1.00 - 0.40 is exactly
   0.60. If remaining < 0.15, no agent starts, the state file is left as it
   was, and the run exits 3 (a turn costs about
   0.14 USD, so a smaller cap can't complete one). Otherwise remaining is the
   cap passed to `run_agent`. Every run is logged with `append_cost`: `task`
   is `plan` for the planner and the task id otherwise; `attempt` is 0 for
   the planner and the task's attempt otherwise. A result with
   `reason="timeout"` or `"invalid_output"` is logged with `cost_usd` equal
   to the cap, since its real cost is unknown.
8. An agent run with `ok=False` other than a budget stop: state `needs_human`
   for that task (or exit 4 for the planner). A budget stop
   (`reason="error_max_budget_usd"`): the task keeps its state, and the run
   exits 3.
9. At the end, print one line per task: id, state, PR URL.

Continuing a stuck task: a person who has fixed a `blocked` or `needs_human`
task sets its `state` to `building` in the state file, and lowers `attempts`
if the task needs more attempts. The next run builds it as attempt
`attempts` + 1, in rework mode if its PR is open.

`--dry-run`: does the exit-2 checks on local files only (the working tree's
spec and tasks, the state file, the cost log), runs no command, agent or
network call, writes no file (not even the lock), prints the step it would
take next and the remaining budget, with the line `dry run: GitHub and
origin/main were not checked`, and exits 0.

`.claude/agents/worker.md` changes:
- The worker reads `CLAUDE.md`, the task file and the spec as they are on
  `origin/main` (`git fetch origin`, then `git show origin/main:<path>`).
- A dependency counts when its task file says `done` or the prompt says its
  pull request is merged.
- The worker uses the branch named in the prompt, and writes the attempt
  number given in the prompt into the task file. It no longer counts
  attempts itself or checks the attempt limit; the orchestrator does.
- Rework mode: when the prompt gives a PR URL, the worker reuses that PR's
  branch. If `../wt-<task-id>` exists it updates it with
  `git pull --ff-only`; otherwise it runs `git worktree add ../wt-<task-id>
  <branch>`. It addresses the review given in the prompt, pushes to the same
  branch, and doesn't open a new PR.
- If the branch named in the prompt already exists and the prompt gives no
  PR URL, the worker stops and says so.

`CLAUDE.md`, "Working on a task": "Never reuse an old branch" becomes "Never
reuse an old branch, except to rework your own open PR when the prompt gives
you its review."

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`. Tests replace
`run_command` and `factory.agents.run_agent` with fakes that record every call
and return scripted results, so no real git, GitHub CLI or Claude command runs.
The fake for `git worktree add --detach` fills the folder from a test fixture.

- AC-1: Each of these exits 2 and starts no agent: a spec id `REQ-7`, a spec
  with `status: draft` on `origin/main`, a spec id with no spec file, and a
  spec with `max_usd: inf`. For `REQ-7` no command is recorded at all.
- AC-2: No task files on `origin/main`, no open plan PR and no leftover plan
  branch or folder: the planner runs once in `../wt-REQ-NNN-plan` on
  `req-<nnn>/plan`; then commit, push and `pr create` are called in that
  order; the URL is printed; exit 4; no worker runs.
- AC-3: No task files and an open plan PR: no agent runs, the PR URL is
  printed, exit 4.
- AC-4: The planner writes no task file: no commit, push or `pr create`; exit 4.
- AC-5: Tasks T1 and T2, T2 depending on T1, T1 approved but not merged: one
  run builds T1 only, and exits 0 with T1 `awaiting_merge` and T2 not started.
  The next run, with T1's PR merged and T1's task file still `review`, builds
  T2, and the worker prompt says T1's PR is merged.
- AC-6: Reviews ending `CHANGES REQUESTED` with `max_attempts: 3`: the worker
  runs 3 times for the task; the prompts for attempts 2 and 3 contain the
  previous review's text and the PR URL; three review files exist in
  `.factory/<spec-id>/`; then the task is `blocked`, exit 4.
- AC-7: A review ending `APPROVE` after a trailing blank line counts as
  `APPROVE`; one ending `Approve.` counts as `NEEDS HUMAN`.
- AC-8: Every agent run produces exactly one `append_cost` row: the planner
  with task `plan` and attempt 0, workers and reviewers with the task id and
  the task's attempt.
- AC-9: With `max_usd: 1.00`: 0.90 logged gives exit 3 and no agent run;
  0.86 logged gives exit 3 (0.14 left); 0.40 logged gives a cap of 0.60;
  0.445 logged gives a cap of 0.55.
- AC-10: An agent result with `reason="error_max_budget_usd"` ends the run
  with exit 3 and the task keeps its state. One with `reason="timeout"` makes
  that task `needs_human`, and its cost row has the cap as `cost_usd`.
- AC-11: A worker after which `gh pr list --head <branch>` finds no PR makes
  the task `needs_human`, saves the worker's text in `.factory/<spec-id>/`,
  and starts no reviewer.
- AC-12: The state file records attempts across runs: a task with
  `attempts: 2` starts its next build as attempt 3, and the state file says
  `attempts: 3`, `state: building` when the worker starts.
- AC-13: Across all tests, no recorded call is `gh pr merge`, `git merge`,
  `git push --force`, `git push -f`, `git reset --hard`, `git branch -D`,
  `git branch -d`, or `git worktree remove` of a folder other than the run's
  own temporary checkout.
- AC-14: `--dry-run` on an approved spec records no command or agent call,
  creates no file, prints the `dry run:` line and exits 0; on a draft spec it
  exits 2.
- AC-15: `.gitignore` contains a line `.factory/`.
- AC-16: Checked as text, after replacing every run of whitespace (including
  line breaks) with one space in both files: `.claude/agents/worker.md` contains `rework mode`,
  `the branch named in the prompt`, `the attempt number given in the prompt`
  and `git show origin/main:`, and no longer contains `increment` or
  `budget.max_attempts`. `CLAUDE.md` contains `except to rework your own open
  PR when the prompt gives you its review`.
- AC-17: A `git push` that exits non-zero during planning prints the error,
  calls no `gh pr create`, and exits 4.
- AC-18: A state file that isn't valid JSON, and a cost log that makes
  `spent_usd` raise `ValueError`, each exit 2 with no agent run.
- AC-19: A leftover local branch `req-<nnn>/plan` with no open plan PR exits
  4, prints the branch name, and runs no agent.
- AC-20: A task found in state `review` with an open PR gets only a reviewer
  run, no worker run. A task found in state `building` with `attempts: 1`
  (an interrupted run, or a person continuing a stuck task) is built as
  attempt 2, and if its PR is open the prompt gives the PR URL.
- AC-21: Independent tasks T1 and T2, where T1's review ends `NEEDS HUMAN`:
  one run builds T1 and then T2, and exits 4.
- AC-22: A task in `awaiting_merge` whose PR is `CLOSED` becomes
  `needs_human` and the run exits 4.
- AC-23: With the lock file present and a draft spec, the run exits 4,
  starts no agent, and the lock file is still there afterwards. After a
  normal run, and after a run that exits 3, no lock file remains.
- AC-24: The spec says `approved` on `origin/main` (the fixture) and `draft`
  in the working tree: the run goes ahead. The reverse exits 2.
- AC-25: A task with `attempts: 2` and a budget with less than 0.15 USD left:
  the run exits 3 and the state file is unchanged (`attempts` still 2).
- AC-26: A review ending `CHANGES REQUESTED`, then the next worker run
  stopped by a budget stop: the state file says `building`, and the next run
  starts a worker in rework mode, not a reviewer.
- AC-27: A task in state `building` with an open PR and `review_file: ""`:
  the worker prompt gives the PR URL and says no review exists yet.
- AC-28: A task whose task file on `origin/main` says `blocked` and whose
  state file entry says `building` with `attempts: 1` is built as attempt 2.
  The same task with no state file entry counts as `blocked`, and the run
  exits 4.
- AC-29: A task in state `review` with an open PR, `verdict: "CHANGES
  REQUESTED"` and an existing `review_file`: no reviewer runs, the saved file
  is posted with `gh pr comment`, and the task goes on to its next attempt.
  With `verdict: ""`, the reviewer runs.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI, the real GitHub CLI or real `git`,
  and never reach the network.
- On Windows, the default command `claude` only finds a `claude.exe` on PATH:
  starting a process ignores `.cmd` files, so a CLI installed as `claude.cmd`
  (for example through npm) needs `FACTORY_CLAUDE` set to its full path
  (REQ-006, found in the review of PR #19).
- Known limit: a run that ends `not_found` is logged at 0.00 USD, and one that
  times out or gives invalid output is logged at its cap, so the logged total
  is an estimate that doesn't undercount those runs.

## Decisions
- 2026-12-21: Spec approval and merging stay with a person; a later spec can
  let the factory merge. (Sam, carried over from the original REQ-004)
- 2026-12-21: Runtime state lives in gitignored `.factory/`; task files stay
  the plan. (Sam, carried over from the original REQ-004)
- 2026-12-21: `risk: high`: this code starts paid agents and pushes to
  GitHub. (Sam, carried over from the original REQ-004)
- 2026-12-22: One run works until it reaches a gate, instead of
  "one stage per run". The readiness check found that "one stage" didn't fit
  building, reviewing and reworking a task. The gates are unchanged.
  (Sam; this changes the wording of decision 1)
- 2026-12-22: The orchestrator, not the worker, counts attempts and
  chooses branch names, so it can find each task's PR with the GitHub CLI.
  (Sam)
- 2026-12-22: `worker.md` gets a rework mode and `CLAUDE.md` an
  exception to "never reuse an old branch", replacing the instructions a
  person gave by hand during REQ-001, REQ-002 and REQ-006. (Sam)
- 2026-12-22: The review text is posted as a PR comment, so a
  person sees it before merging. (Sam)
- 2026-12-22: A budget that isn't a finite number above 0 means the
  spec can't be run. The review of PR #16 found that the REQ-004 reader
  accepts `max_usd: inf`, which would disable the budget check. (Sam)
- 2026-12-22: Readiness answers: specs and tasks are read from `origin/main`;
  a dependency counts once its PR is merged; failed commands exit 4 and
  unreadable files exit 2; leftovers and locks are reported, never deleted;
  a run builds every ready task and resumes from the state file; reviews and
  worker texts are saved in `.factory/<spec-id>/`; the cap is rounded down to
  whole cents, and a timed-out run counts as spending its whole cap. (Sam,
  readiness check)
- 2026-12-22: Readiness answers, round 2: cents are computed from
  `Decimal(str(x))`; the budget is checked before an attempt is counted; a
  lock held by another run exits 4 first and is left alone; the planner's
  prompt names the spec; rework without a review works from the PR;
  `verdict` holds the normalized verdict; `CHANGES REQUESTED` sets the state
  back to `building` at once. (Sam, readiness check)
- 2026-12-22: Readiness answers, round 3: AC-16 compares text with
  whitespace collapsed, so files keep their usual line wrapping; a person's
  `building` in the state file wins over a task file that says `blocked`.
  (Sam, readiness check)
- 2026-12-22: If posting a saved review fails, the next run posts the saved
  review and acts on its verdict instead of paying for a new review. Found in
  the review of PR #25. (Sam)
- 2026-12-22: With an open plan PR and the budget used up, the run exits 4,
  not 3: no agent would start, and the person has to merge the plan PR
  first. Found in the review of PR #23; Sam kept exit 4 when sending T1 back
  for attempt 2. (Sam)

## Open questions
