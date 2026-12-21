---
id: REQ-002
title: Claim files are complete when they appear and are deleted only when stale
status: in-progress
approved_by: Sam
priority: medium
depends_on: [REQ-001]
owns:
  - factory/queue.py
  - tests/test_queue_claim_integrity.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: low
verify: pytest tests/test_queue_claim.py tests/test_queue_claim_integrity.py -q
---

## Why
The reviews of REQ-001 (PR #4) found ways a live claim can be deleted, which
lets a second worker take a task that already has an owner: the exact failure
REQ-001 exists to prevent. A claim file is empty between its creation and the
write of its JSON, and REQ-001 AC-6 counts an empty claim as stale. A claim
that can't be read for a reason other than its content is also deleted. This
spec closes those gaps and the test gaps the reviews found.

## Scope
- Claim files that hold their complete JSON from the moment they exist.
- `release_stale` deletes a claim only when its content says it is stale.
- Task files whose `id` doesn't match their file name, or whose `created_at`
  has no timezone, are skipped like other unusable task files.
- Tests for the claim file's content and for the `id` tie-break on its own.

## Out of scope
- Removing leftover temporary files. A later spec can add cleanup.
- Any change to the public signatures of `claim_next`, `release_stale` or `Task`.
- Changing a task's `status` field (as in REQ-001).
- Retrying failed claims.

## Interface
No signature changes. Behavior changes in `factory/queue.py`:

- `claim_next` writes the claim JSON to a temporary file in `queue_dir`, then
  creates `<task_id>.claim` with `os.link(temp, claim)`. `os.link` raises
  `FileExistsError` when the claim exists: that means another worker won, and
  `claim_next` tries the next ready task. Any other `OSError` from `os.link`
  is raised to the caller.
- `claim_next` deletes every temporary file it created before it returns or
  raises: after a successful link, after a lost race, and after any error.
- A temporary file is created with
  `tempfile.mkstemp(dir=queue_dir, prefix=f".{task_id}.", suffix=".claimtmp")`,
  so its name is unique, starts with `.`, ends with `.claimtmp`, and never
  ends in `.claim` or `.json`.
- `release_stale` reads each claim. Content problems (invalid JSON, a missing
  or unusable `claimed_at`, as in REQ-001 AC-6 and AC-11) make the claim
  stale. An `OSError` while reading makes it not stale: the claim stays, and
  a warning naming the file is logged.
- In `release_stale`, a `FileNotFoundError` while reading or deleting a claim
  means another process removed it: the claim is skipped, its id isn't
  returned, and no warning is logged. This rule comes before the `OSError`
  rule above.
- If deleting a stale claim raises any other `OSError`, the claim stays, its
  id isn't returned, a warning naming the file is logged, and nothing is raised.
- A task file is unusable, and is skipped with a warning as in REQ-001 AC-9,
  when its `id` differs from its file name without `.json`, or when its
  `created_at` has no timezone.
- A dependency whose task file is unusable counts as not done, whatever its
  `status` says, so its dependents are never claimed.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given 50 ready tasks, 5 worker processes calling `claim_next` until it
  returns `None`, and 1 process calling `release_stale(queue_dir,
  max_age_s=3600)` in a loop at the same time, then at the end all 50 tasks
  have a `.claim` file and `release_stale` never returned a task id.
- AC-2: After `claim_next(queue_dir, "w-7")` returns a task, its `.claim` file
  holds a JSON object with `"worker": "w-7"` and a `"claimed_at"` that is
  ISO-8601 with a UTC offset and is within 5 s of the call.
- AC-3: Given writing the temporary file raises `OSError` (simulated in the
  test), `claim_next` raises that `OSError`, and `queue_dir` holds no
  `.claim` file and no `.claimtmp` file for that task.
- AC-4: Given leftover `.claimtmp` files in `queue_dir`, `claim_next` and
  `release_stale` don't treat them as claims or tasks, don't delete them,
  and don't raise.
- AC-5: Given a valid claim whose read raises `PermissionError` (simulated in
  the test, because the course server runs as root), `release_stale` keeps
  the file, doesn't return its id, logs one warning naming it, and doesn't raise.
- AC-6: Given tasks with ids `T-a` and `T-a-` and equal `created_at`,
  `claim_next` returns `T-a`. (The file `T-a-.json` sorts before `T-a.json`,
  so this test fails if the `id` tie-break is removed.)
- AC-7: A task file `T-1.json` whose `id` is `T-2` is never claimed, and
  `claim_next` logs one warning naming `T-1.json`.
- AC-8: A task file whose `created_at` has no timezone is never claimed, and
  `claim_next` logs one warning naming the file.
- AC-9: All tests in `tests/test_queue_claim.py` still pass.
- AC-10: Given one ready task and `os.link` raising `FileExistsError`
  (simulated in the test), `claim_next` returns `None` and `queue_dir` holds
  no `.claimtmp` file.
- AC-11: Given `os.link` raising `PermissionError` (simulated in the test),
  `claim_next` raises that error, and `queue_dir` holds no `.claim` file and
  no `.claimtmp` file for that task.
- AC-12: Given 20 ready tasks and 20 threads in one process calling
  `claim_next` at the same time, each thread gets a different task, all 20
  tasks have a `.claim` file, and `queue_dir` holds no `.claimtmp` file.
- AC-13: Given task `T-2` that depends on `T-1`, where `T-1.json` has status
  `done` but `id` `T-9`, `claim_next` never returns `T-2`.
- AC-14: Given a claim whose read raises `FileNotFoundError` (simulated in the
  test), `release_stale` doesn't return its id, logs no warning, and doesn't raise.
- AC-15: Given a stale claim whose delete raises `PermissionError` (simulated
  in the test), `release_stale` keeps the file, doesn't return its id, logs
  one warning naming it, and doesn't raise.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. Windows isn't required, but the verify command is also
  run on Windows during development.
- This spec replaces REQ-001's constraint "Atomic claim via `os.open(...,
  O_CREAT | O_EXCL ...)`" with the `os.link` approach in Interface.

## Decisions
- 2026-12-21: Create claims with `os.link` from a complete temporary file, so a
  claim is never visible half-written. Chosen over a grace period, which would
  need file times and a guessed number of seconds. (Sam)
- 2026-12-21: A read error isn't evidence that a claim is stale, so the claim
  is kept and a warning is logged. (Sam)
- 2026-12-21: A task `created_at` without a timezone is unusable,
  matching how REQ-001 treats `claimed_at` and `now`. This replaces the
  worker's choice in PR #4 to read it as UTC. (Sam)
- 2026-12-21: `claim_next` always removes its own temporary files; leftovers
  come only from crashes (AC-4). Errors from `os.link` other than a lost race
  are raised. (Sam, readiness check)
- 2026-12-21: Temporary file names come from `tempfile.mkstemp`, so two claims
  in one process can't collide. (Sam)
- 2026-12-21: A dependency with an unusable task file counts as not done, like
  a missing one in REQ-001. (Sam)
- 2026-12-21: A claim that disappears during `release_stale` was removed by
  someone else: skipped without a warning. A failed delete keeps the claim,
  with a warning. (Sam)

## Open questions
