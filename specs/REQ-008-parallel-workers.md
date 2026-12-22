---
id: REQ-008
title: The orchestrator runs up to max_workers independent tasks at the same time
status: draft
approved_by:
priority: medium
depends_on: [REQ-007]
owns:
  - factory/orchestrate.py
  - tests/test_orchestrate_parallel.py
budget:
  max_usd: 4.00
  max_attempts: 3
risk: high
verify: pytest tests -q
---

## Why
REQ-007 builds one task at a time. When a spec has tasks that don't share
files, they could be built at the same time. Chapter 3 says to start with one
worker and run several only once one worker reliably produces pull requests a
person can merge, so this spec comes last of the four split from the original
orchestrator draft. It is also where the factory's claim queue
(`factory/queue.py`, REQ-001 to REQ-003) gets used.

## Scope
- A `--max-workers N` option for `python -m factory.orchestrate`.
- Building up to `N` ready tasks at the same time, using `factory.queue` to
  hand each task to exactly one worker.
- Sharing the spec's remaining budget between workers running at the same time.

## Out of scope
- Running tasks from more than one spec at the same time.
- Changing REQ-007's gates, verdict handling or rework rules.

## Interface
To be settled at readiness. Starting points:

- `--max-workers` from 1 to 4, default 1. Other values exit 2 before any
  command or agent runs. With 1, behavior is exactly REQ-007's.
- Ready tasks are written as queue entries in `.factory/queue/<spec-id>/`,
  and each worker slot gets its task from `claim_next`.
- Before starting a worker, its cap is the remaining budget divided by the
  number of workers that would then be running.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given 3 independent ready tasks and `--max-workers 2`, at no moment do
  more than 2 worker runs overlap, and all 3 tasks get a worker run.
- AC-2: `--max-workers 0` and `--max-workers 5` exit 2 with no command or agent call.
- AC-3: With `--max-workers 1`, the recorded calls equal those of the same
  REQ-007 scenario.
- AC-4: Two tasks running at the same time never get caps that add up to more
  than the remaining budget.
- AC-5: All REQ-007 tests still pass.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI, the real GitHub CLI or real `git`.

## Decisions
- 2026-12-21: `max_workers` defaults to 1 and is capped at 4, as chapter 3
  says to start with one worker. (Sam, carried over from the original REQ-004)
- 2026-12-21: `risk: high`: this code starts paid agents in parallel. (Sam,
  carried over from the original REQ-004)

## Open questions
- Is a budget split per running worker (Interface) right, given that a single
  turn costs about 0.14 USD and caps below that stop after one turn?
- How do queue entries map to REQ-007's state file, and who releases a claim
  when a task goes to rework?
- Do reviewers also run in parallel, or one at a time?
- `append_cost` (REQ-006) checks whether `logs/costs.csv` exists and then
  appends, so two workers starting at the same time could both write the
  header, and `spent_usd` would then raise `ValueError`. Who writes the cost
  log when workers run in parallel? (found in the review of PR #19)
