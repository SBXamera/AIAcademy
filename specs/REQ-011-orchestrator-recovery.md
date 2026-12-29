---
id: REQ-011
title: The orchestrator sees a person's merge of a needs_human task, and a launch failure costs no attempt
status: draft
approved_by:
priority: medium
depends_on: [REQ-009, REQ-010]
owns:
  - factory/orchestrate.py
  - tests/test_orchestrate_recovery.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: high
verify: pytest tests -q
---

## Why
The first real factory run (REQ-005, 2026-12-29) stopped three times for
reasons that weren't the task's fault, and each time a person had to edit
`.factory/REQ-005.json` by hand before the factory could go on:
- `gh` and then `claude` weren't on the PATH of the shell that started the
  orchestrator. The worker never started, but `run_agent`'s `not_found` was
  counted as attempt 1 (cost log: `worker,1,0.0000,false,not_found`) and the
  task went to `needs_human`.
- The reviewer approved on a condition ("APPROVE (a human should confirm the
  AC-1 test passes on Linux before merging)"), which is correctly recorded as
  `needs_human`. A person met the condition and merged the PR, but
  `check_merges` only asks GitHub about `awaiting_merge` tasks, so every
  later run still exited 4.

Both questions were first raised in REQ-010 (and the first in REQ-009) and
moved here so REQ-010 can be built without waiting for REQ-009.

## Scope
- A task in `needs_human` whose PR a person merged counts as done.
- A launch failure of the planner, a worker or the reviewer stops the run
  with exit 4 without using up an attempt or changing the task's state.
- Before it does anything, a run checks that the GitHub CLI and the Claude
  command can be found, and stops with a clear message if not.

## Out of scope
- Anything in `factory/agents.py`, including which reasons exist (REQ-009).
- Changing the cost log's format, or leaving launch failures out of it.
- Retrying a launch failure inside the same run.
- Writing `done` into task or spec files, and removing task worktrees and
  branches after a merge (a later spec).
- Changing how a `CLOSED` PR or a review verdict is handled.
- Changing REQ-010's behaviour, including its cleanup after a failed planner.

## Interface
`factory/orchestrate.py`, no signature changes to existing functions:

- `LAUNCH_FAILURES = ("not_found", "bad_cwd", "launch_failed")`, a module
  constant: the `AgentResult.reason` values that mean the agent never started.
- `check_merges` also asks `gh pr view <url> --json state` about every task
  whose state is `needs_human` and whose `pr_url` isn't empty. `MERGED` adds
  it to the merged set, so it is reported `done`. `OPEN` and `CLOSED` leave it
  `needs_human`. A `needs_human` task without a PR URL is not asked about.
- A launch failure, checked right after `run_logged_agent` returns:
  - **Worker:** the task's `attempts` and `state` in the state file are put
    back to what they were before this attempt, and saved.
  - **Reviewer:** the task stays in `review` with its PR URL.
  - **Planner:** REQ-010's cleanup of the plan branch and folder applies as
    for any other planner failure.
  - In every case the run prints `<agent> could not start (<reason>);
    nothing was counted. Fix it and run again.` and exits 4. The cost row
    that `run_logged_agent` already wrote (`0.0000`, `ok=false`, the reason)
    stays.
- Start-up check, after the lock is taken and before the budget is read or
  anything is created: `shutil.which(gh())` and `shutil.which` of the
  command `run_agent` would start (`FACTORY_CLAUDE`, else `claude`). If
  either is `None`, the run prints the missing command and `is it on the
  PATH of this shell?`, and exits 4 with no agent run, no cost row and no
  state-file change.
- `--dry-run` runs the same check and prints `missing: <command>` for each
  one it can't find, but still exits 0.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`. Tests use REQ-007's
fakes and patch `shutil.which`; no real git, GitHub CLI or Claude command
runs.

- AC-1: A task in `needs_human` with a PR URL whose `gh pr view` answers
  `MERGED`, and no other task: the run reports it `done` and exits 0.
- AC-2: The same task with `gh pr view` answering `OPEN`, and with `CLOSED`:
  it stays `needs_human` and the run exits 4.
- AC-3: A task in `needs_human` with an empty PR URL: no `gh pr view` call is
  recorded for it, it stays `needs_human`, and the run exits 4.
- AC-4: The worker's fake `run_agent` returns each reason in
  `LAUNCH_FAILURES`: the run exits 4, the state file's `attempts` and
  `state` for the task equal their values before the run, the cost log has a
  row with that reason and `0.0000`, and no `gh pr list` is recorded after
  the worker. A second run with a working fake runs the worker with the same
  attempt number.
- AC-5: The reviewer's fake returns `not_found`: the run exits 4, the task
  stays `review` with its PR URL, and a second run starts a reviewer and no
  worker.
- AC-6: The planner's fake returns `not_found`: the run exits 4 and prints
  `planner could not start (not_found)`.
- AC-7: The worker's fake returns `ok=False` with reason `timeout`: the
  attempt is counted and the task goes to `needs_human`, as before this spec.
- AC-8: `shutil.which` returns `None` for the GitHub CLI: the run exits 4,
  prints its name, runs no agent, writes no cost row and doesn't change the
  state file. The same with `FACTORY_CLAUDE` naming a command `shutil.which`
  can't find.
- AC-9: `--dry-run` with the Claude command missing prints
  `missing: <that command>` and exits 0.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- On the development machine (Windows), run the verify command with
  Python 3.11: `py -3.11 -m pytest tests -q`. The default `python` there is 3.14.
- Tests never start the real Claude CLI, the real GitHub CLI or real `git`,
  and never reach the network.
- New tests go in `tests/test_orchestrate_recovery.py`, so this spec doesn't
  edit REQ-010's `tests/test_orchestrate.py`.

## Decisions
- (proposed) A `needs_human` task whose PR is merged counts as done: a person
  merging it is the person stepping in. A closed PR stays `needs_human`.
  (Claude, for Sam to decide)
- (proposed) A launch failure uses up no attempt and leaves the task as it
  was, so fixing the PATH or the folder and running again is enough. Its cost
  row stays, as honest history that costs nothing. (Claude, for Sam to decide)
- (proposed) The same applies to the planner, the worker and the reviewer,
  because all three start through `run_agent`. (Claude, for Sam to decide)
- (proposed) A start-up check finds a missing `gh` or Claude command before
  anything is logged; `--dry-run` reports it too, since that's where a person
  looks first. (Claude, for Sam to decide)

## Open questions
