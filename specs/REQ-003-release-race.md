---
id: REQ-003
title: Concurrent stale-claim releases never delete a live claim
status: draft
approved_by:
priority: medium
depends_on: [REQ-002]
owns:
  - factory/queue.py
  - tests/test_queue_release_race.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: low
verify: pytest tests/test_queue_claim.py tests/test_queue_claim_integrity.py tests/test_queue_release_race.py -q
---

## Why
Both reviews of PR #8 found that `release_stale` reads a claim and deletes it
later, without checking that it is still the same claim. With two releasers,
this order of events deletes a live claim: A reads a stale claim; B deletes it;
a worker claims the task again; A deletes the new claim. A second worker can
then take a task that has an owner, which REQ-001 exists to prevent. The gap
has existed since REQ-001. The same review found that claim files are now
readable only by their owner, which would make every claim unreadable to a
releaser running as another user.

## Scope
- Two or more `release_stale` calls at the same time never delete a claim that
  was created after they read the queue.
- Claim files can be read by other users again.

## Out of scope
- Any change to `claim_next`'s claiming rules or to REQ-001's rule that a
  crashed worker blocks only its own task.
- Two releasers breaking the same abandoned release lock at the same moment
  (needs a crashed releaser plus a simultaneous break). A later spec can cover it.
- Signature changes to `claim_next`, `release_stale` or `Task`.
- Retrying failed tasks; changing a task's `status`.

## Interface
No signature changes. Behavior changes in `factory/queue.py`:

- Proposed (see Decisions): `release_stale` first takes a queue-wide release
  lock, `<queue_dir>/.release.lock`, created like a claim (complete temporary
  file, then `os.link`) and holding JSON `{"pid": int, "locked_at": ISO-8601 UTC}`.
  - If the lock exists and is at most `RELEASE_LOCK_TIMEOUT_S` (module
    constant, 300) seconds old, `release_stale` returns `[]` without reading
    or deleting any claim.
  - If it is older, or its content is unusable, `release_stale` deletes it,
    logs a warning naming it, and tries once more to take the lock.
  - `release_stale` deletes its own lock before it returns or raises.
- Workers never read or write the release lock.
- `claim_next` sets a claim's mode to `0o644` before linking it into place.
  On Windows the mode call has no effect and isn't checked.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given a stale claim for `T-1`, a first `release_stale` that has read
  it but not yet deleted it (paused in the test), a second `release_stale`
  that runs to completion, and then a worker that claims `T-1` again: when
  the first call finishes, the new claim for `T-1` still exists, and `T-1`
  was returned by at most one of the two calls.
- AC-2: Given 10 stale claims and 4 processes calling `release_stale` at the
  same time, each of the 10 ids is returned by exactly one call in total,
  no `.claim` file remains, and every process exits with code 0.
- AC-3: On Linux, after `claim_next` returns a task, its `.claim` file's mode
  includes read permission for group and others (`0o044`). The test is
  skipped on Windows.
- AC-4: Given a `.release.lock` younger than 300 s, `release_stale` returns
  `[]` and every `.claim` file is unchanged.
- AC-5: Given a `.release.lock` older than 300 s, or one that isn't valid
  JSON, `release_stale` deletes it, logs one warning naming it, and releases
  stale claims as usual.
- AC-6: After `release_stale` returns, and after it raises (simulated in the
  test), no `.release.lock` file it created remains.
- AC-7: `claim_next` neither reads nor waits for `.release.lock`: with a fresh
  lock present, it still claims a ready task.
- AC-8: All tests in `tests/test_queue_claim.py` and
  `tests/test_queue_claim_integrity.py` still pass.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. Windows isn't required, but the verify command is also
  run on Windows during development.
- Tests that need a pause between steps simulate it (for example by patching a
  read), never by sleeping and hoping for a particular order.

## Decisions
- 2026-12-21: Proposed: serialize releasers with a release lock. Workers only
  create a claim where none exists, and only releasers delete claims, so one
  releaser at a time removes the race. Workers are unaffected. Alternative
  considered: re-read the claim just before deleting it, which narrows the
  window but doesn't close it. (Claude, for Sam to decide)
- 2026-12-21: Proposed: an abandoned release lock is broken after 300 s, so a
  crashed releaser delays cleanup by at most 5 minutes. (Claude, for Sam to decide)
- 2026-12-21: Proposed: claim files get mode `0o644`, as they had under
  REQ-001, so a releaser running as another user can read them. (Claude, for Sam to decide)

## Open questions
