---
id: REQ-003
title: Concurrent stale-claim releases never delete a live claim
status: in-progress
approved_by: Sam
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

- Order in `release_stale`: check `now` (REQ-001 AC-16), then return `[]` for
  a missing `queue_dir` (REQ-001 AC-14), then take the release lock, then
  release claims as in REQ-002.
- The release lock is `<queue_dir>/.release.lock`, holding JSON
  `{"pid": int, "locked_at": ISO-8601 UTC}`. It is created like a claim: its
  JSON is written to a temporary file from
  `tempfile.mkstemp(dir=queue_dir, prefix=".release.", suffix=".claimtmp")`,
  which is then linked to `.release.lock` with `os.link`. REQ-002's rule for
  temporary files applies: the temporary file is removed on every path, with
  a warning if that fails.
- `locked_at` in the lock a release writes is its `now` argument, or the
  current UTC time when `now` is `None`.
- Lock age is `now - locked_at`, using the `now` argument (default: current
  UTC time), never file times. A lock whose age is at most
  `RELEASE_LOCK_TIMEOUT_S` (module constant, 300) is fresh; a `locked_at` in
  the future is fresh.
- A lock's content is unusable under the same rules as a claim's in REQ-002:
  an empty file, invalid JSON, JSON that isn't an object, or a `locked_at`
  that is missing, not a string, not ISO-8601, or without a timezone.
- Taking the lock:
  - `os.link` succeeds: the lock is taken.
  - `FileExistsError` and the existing lock is fresh: `release_stale` returns
    `[]` without reading or deleting any claim.
  - `FileExistsError` and the existing lock is older or unusable: delete it,
    log one warning naming it, and try `os.link` once more. If deleting raises
    `FileNotFoundError`, go on to the retry. If deleting raises another
    `OSError`, log a warning and return `[]`. If the retry raises
    `FileExistsError`, return `[]`.
  - Any other `OSError` from `os.link`: remove the temporary file and raise.
- An existing lock that can't be read (`OSError`) is treated as fresh:
  `release_stale` logs a warning and returns `[]`.
- `release_stale` deletes its own lock before it returns or raises. If that
  delete raises `OSError`, it logs a warning and doesn't raise.
- Workers never read or write the release lock.
- File calls for the lock: an existing `.release.lock` is read with the
  built-in `open()`, and every delete of `.release.lock` (breaking an old lock
  and removing its own) uses `os.unlink`. Claims keep using `Path.read_text`
  and `Path.unlink`, so tests that patch those for claims see no lock calls.
- `claim_next` calls `os.chmod(temp, 0o644)` on the claim's temporary file
  before `os.link`, so the `.claim` file has mode `0o644`. If `os.chmod`
  raises `OSError`, `claim_next` removes the temporary file and raises.
  On Windows the mode isn't checked.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: In this order, in one test: (1) a stale claim for `T-1` exists;
  (2) release A takes the lock and pauses right after reading `T-1.claim`
  (the read is patched to wait on an event); (3) release B runs, returns `[]`
  and deletes nothing; (4) A resumes, deletes the stale claim and returns
  `["T-1"]`; (5) `claim_next` claims `T-1` again; (6) release C runs with the
  same `now` as A. At the end the new claim for `T-1` exists, C returned `[]`,
  and no `.release.lock` remains.
- AC-2: Given 10 stale claims and 4 processes calling `release_stale` at the
  same time, each of the 10 ids is returned by exactly one call in total,
  no `.claim` file remains, and every process exits with code 0.
- AC-3: On Linux, after `claim_next` returns a task, its `.claim` file's mode
  includes read permission for group and others (`0o044`). The test is
  skipped on Windows.
- AC-4: Given a `.release.lock` younger than 300 s, `release_stale` returns
  `[]` and every `.claim` file is unchanged.
- AC-5: Given a `.release.lock` that is 301 s old, or empty, or not valid
  JSON, or has a `locked_at` without a timezone, `release_stale` deletes it,
  logs one warning naming it, and releases stale claims as usual. A lock
  exactly 300 s old, or with a `locked_at` in the future, counts as fresh.
- AC-6: After `release_stale` returns, and after it raises because listing
  the claims raises `RuntimeError` (simulated in the test), no
  `.release.lock` and no `.claimtmp` file remains, and the `RuntimeError`
  reaches the caller.
- AC-7: `claim_next` neither reads nor waits for `.release.lock`: with a fresh
  lock present, it still claims a ready task.
- AC-8: All tests in `tests/test_queue_claim.py` and
  `tests/test_queue_claim_integrity.py` still pass.
- AC-9: Given an old lock whose retry `os.link` raises `FileExistsError`
  (simulated), `release_stale` returns `[]` and deletes no claim.
- AC-10: Given `os.unlink` patched to raise `PermissionError` only for paths
  ending in `.release.lock` (other paths deleted as usual), `release_stale`
  returns its normal result, logs one warning naming `.release.lock`, and
  doesn't raise.
- AC-11: `release_stale(queue_dir, now=<datetime without timezone>)` raises
  `ValueError` and creates no `.release.lock` and no `.claimtmp` file.
- AC-12: Given `os.chmod` raising `PermissionError` (simulated), `claim_next`
  raises it and `queue_dir` holds no `.claim` and no `.claimtmp` file.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. Windows isn't required, but the verify command is also
  run on Windows during development.
- Tests that need a pause between steps simulate it (for example by patching a
  read), never by sleeping and hoping for a particular order.

## Decisions
- 2026-12-21: Serialize releasers with a release lock. Workers only
  create a claim where none exists, and only releasers delete claims, so one
  releaser at a time removes the race. Workers are unaffected. Alternative
  considered: re-read the claim just before deleting it, which narrows the
  window but doesn't close it. (Sam)
- 2026-12-21: An abandoned release lock is broken after 300 s, so a crashed
  releaser delays cleanup by at most 5 minutes. (Sam)
- 2026-12-21: Claim files get mode `0o644`, as they had under REQ-001, so a
  releaser running as another user can read them. (Sam)
- 2026-12-21: Readiness answers: lock age comes from `locked_at` and the
  `now` argument; unusable lock content follows REQ-002's claim rules; the
  lock is taken after the input checks; the lock's temporary file follows
  REQ-002's rule; failure paths return `[]` or raise as listed in Interface.
  AC-1 was rewritten as a step-by-step sequence, because the original
  contradicted the lock. (Sam, readiness check)
- 2026-12-21: A release stamps its lock with the same `now` it measures with,
  so writing and measuring use one clock, also in tests. (Sam)
- 2026-12-21: The lock is read with `open()` and deleted with `os.unlink`,
  separate from the `Path` calls used for claims, because REQ-002's tests
  patch `Path.read_text` and `Path.unlink` for the whole process and expect
  exactly one warning (REQ-003 AC-8). (Sam, readiness check)

## Open questions
