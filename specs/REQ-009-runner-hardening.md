---
id: REQ-009
title: The agent runner reports every launch failure, never blocks on its prompt, and rejects impossible costs
status: draft
approved_by:
priority: medium
depends_on: [REQ-006]
owns:
  - factory/agents.py
  - tests/test_agents_hardening.py
  - tests/fake_claude.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: high
verify: pytest tests/test_agents.py tests/test_agents_hardening.py -q
---

## Why
The three reviews of PR #19 (REQ-006) found gaps that REQ-006 didn't name.
They're harmless in tests but matter once the orchestrator (REQ-007) runs
paid agents unattended:
- A missing working folder is reported as `not_found`, which the orchestrator
  would read as "the Claude CLI is missing".
- Other launch errors are raised instead of returned.
- On Python 3.11 under Windows, a large prompt sent to an agent that stops
  reading could block past the time limit.
- The cost log accepts `nan` and `inf` as costs, which would quietly break
  every budget comparison.

Seen in a real run on 2026-12-29 (REQ-005): `claude` wasn't on the PATH of
the shell that started the orchestrator, so `run_agent` returned `not_found`.
The orchestrator logged it as a failed worker attempt (`attempt 1`,
`0.0000` USD, `ok=false`), used up one of the task's three attempts, and set
the task to `needs_human`. No agent ever started. A person had to reset the
state file by hand before the real attempt could run.

## Scope
- `run_agent` returns a result for every launch failure; it never raises one.
- `run_agent` can't block on writing the prompt, on any Python version.
- The tree kill after a timeout has its own time limit.
- `spent_usd` rejects costs that aren't finite numbers of 0 or more.

## Out of scope
- Finding or killing descendants that `taskkill /T` can't reach (processes
  whose parent already exited), for example with Windows job objects.
- The reader thread and pipe that stay open after a timeout until an escaped
  descendant exits (the wait is already bounded).
- Writing the cost log from parallel workers (REQ-008).
- Any call to the real Claude CLI in tests.
- Changing anything else in REQ-006's behaviour or signatures.

## Interface
No signature changes in `factory/agents.py`. Behaviour changes:

- If `cwd` doesn't exist or isn't a folder, `run_agent` returns `ok=False`,
  `reason="bad_cwd"`, `cost_usd=0.0`, `exit_code=-1`, without starting a
  process.
- `reason="not_found"` stays for an executable that can't be found. Any
  other `OSError` while starting the process (for example `PermissionError`
  for a file that isn't executable) returns `ok=False`,
  `reason="launch_failed"`, `cost_usd=0.0`, `exit_code=-1`.
- The prompt is written to a temporary file, encoded as UTF-8, and that file
  is the process's standard input. The file is deleted after the run, in
  every case.
- The `taskkill` call on Windows has a time limit, the module constant
  `KILL_TIMEOUT_S = 30` (seconds), passed as `subprocess.run(..., timeout=)`.
  If it runs out (`subprocess.TimeoutExpired`), `run_agent` goes on to
  `proc.kill()` as it does today and still returns `reason="timeout"`; it
  never raises. Today that exception isn't caught, because it isn't an
  `OSError`.
- `spent_usd` raises `ValueError` naming the line number when `cost_usd` is
  `nan`, `inf`, `-inf` or below 0.

`tests/fake_claude.py` gets a mode, chosen through an environment variable,
in which it never reads standard input and sleeps.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given a `cwd` that doesn't exist, `run_agent` returns `ok=False`,
  `reason="bad_cwd"`, `cost_usd=0.0`, `exit_code=-1`, and the fake records
  nothing (it was never started).
- AC-2: Given a `cwd` that is a file, `run_agent` returns
  `reason="bad_cwd"` as in AC-1.
- AC-3: Given `command` naming a file that exists but can't be executed
  (Linux: a file without the execute bit; skipped on Windows),
  `run_agent` returns `ok=False`, `reason="launch_failed"`, `exit_code=-1`
  and doesn't raise.
- AC-4: Given the fake never reads standard input and sleeps longer than
  `timeout_s=2`, and a prompt of 1 000 000 characters, `run_agent` returns
  within 30 s with `reason="timeout"`.
- AC-5: After AC-1, AC-4 and a successful run, no temporary prompt file
  written by `run_agent` remains (checked by pointing the temporary folder
  at a test folder).
- AC-6: Given a log whose line 2 has `cost_usd` `nan`, `inf` or `-0.5`,
  `spent_usd` raises `ValueError` whose message contains `line 2`. A cost of
  `0.0000` is accepted.
- AC-7: All REQ-006 tests in `tests/test_agents.py` still pass unchanged.
- AC-8: On Windows (skipped elsewhere), given the fake sleeps longer than
  `timeout_s=2` and the `taskkill` call never finishes (`subprocess.run` in
  `factory.agents` patched to raise `subprocess.TimeoutExpired`, after
  recording its arguments), `run_agent` returns `ok=False`,
  `reason="timeout"`, `exit_code=-1` and doesn't raise; the recorded call
  was `taskkill` with `timeout=KILL_TIMEOUT_S`; and the fake's process is
  no longer running afterwards.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI and never reach the network.
- On the development machine (Windows), run the verify command with
  Python 3.11: `py -3.11 -m pytest tests/test_agents.py tests/test_agents_hardening.py -q`.
  The default `python` there is 3.14, whose `communicate` already writes the
  prompt from a separate thread on Windows, so AC-4 could pass on 3.14 before
  the change. Show AC-4 failing on 3.11 before the change, and say so in the PR.

## Decisions
- 2026-12-29: A missing or wrong working folder gets its own reason,
  `bad_cwd`, so the orchestrator doesn't mistake it for a missing CLI.
  (Sam)
- 2026-12-29: Every other launch error becomes `launch_failed` instead of an
  exception, so REQ-006's promise that `run_agent` returns a result holds for
  all launch failures. (Sam)
- 2026-12-29: The prompt goes through a temporary file instead of a pipe, so
  writing it can never block, whatever the Python version or the agent does.
  (Sam)
- 2026-12-29: Negative costs are rejected along with `nan` and `inf`; a real
  run can't cost less than nothing. (Sam)
- 2026-12-29: The `taskkill` time limit gets its own criterion (AC-8), so the
  scope item is tested and not only described. (Sam)
- 2026-12-29: The project stays on Python 3.11. On the development machine,
  which also has 3.14 as its default `python`, the verify command is run with
  `py -3.11`, so AC-4 is checked on the version it is about. (Sam)

## Open questions
- A launch failure (`not_found`, `bad_cwd`, `launch_failed`) costs nothing
  and starts no agent, but today the orchestrator counts it as an attempt
  and logs it as a failed run (see Why). Should it stop the run without
  using up an attempt, and should the cost log record it at all? That
  change is in `factory/orchestrate.py`, which this spec doesn't own: add
  it to REQ-010, or to a new spec? REQ-009 only makes sure every launch
  failure comes back as one of these reasons.
