---
id: REQ-005
title: The release lock can be read and broken by releasers running as other users
status: draft
approved_by:
priority: low
depends_on: [REQ-003]
owns:
  - factory/queue.py
  - tests/test_queue_lock_mode.py
budget:
  max_usd: 2.00
  max_attempts: 3
risk: low
verify: pytest tests/test_queue_claim.py tests/test_queue_claim_integrity.py tests/test_queue_release_race.py tests/test_queue_lock_mode.py -q
---

## Why
The review of PR #12 found that `.release.lock` keeps the owner-only mode that
`tempfile.mkstemp` gives it, and REQ-003 says a lock that can't be read counts
as fresh. If a releaser crashes, a releaser running as another user can never
read its lock, so it never breaks it, and stale claims are never released.
That contradicts REQ-003's decision that a crashed releaser delays cleanup by
at most 5 minutes. On the course server everything runs as root, so this
doesn't happen there today.

## Scope
- The release lock is readable by other users, like claim files.

## Out of scope
- Changing REQ-003's rule that a lock which can't be read counts as fresh.
- Any other change to the release lock's rules, or to claims.
- Signature changes to `claim_next`, `release_stale` or `Task`.

## Interface
No signature changes. Behavior change in `factory/queue.py`:

- When `release_stale` creates its lock, it calls `os.chmod(temp, 0o644)` on
  the lock's temporary file before `os.link`, as `claim_next` does for claims
  (REQ-003). If `os.chmod` raises `OSError`, `release_stale` removes the
  temporary file and raises, and no `.release.lock` is created.
- On Windows the mode isn't checked.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: On Linux, while a `release_stale` call holds the lock (paused in the
  test by patching the read of a claim to wait on a `threading.Event`), the
  mode of `.release.lock` includes read permission for group and others
  (`0o044`). The test is skipped on Windows.
- AC-2: Given `os.chmod` raising `PermissionError` for the lock's temporary
  file (simulated), `release_stale` raises it, and `queue_dir` holds no
  `.release.lock` and no `.claimtmp` file.
- AC-3: All tests in `tests/test_queue_claim.py`,
  `tests/test_queue_claim_integrity.py` and `tests/test_queue_release_race.py`
  still pass unchanged.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- The AC-2 test patches `os.chmod` only for the lock's temporary file, so that
  REQ-003's claim tests aren't affected.

## Decisions
- 2026-12-21: Proposed: give the lock mode `0o644`, the same fix REQ-003 made
  for claims, and keep REQ-003's "unreadable means fresh" rule. Breaking a
  lock that can't be read would need file times, which REQ-001 ruled out.
  (Claude, for Sam to decide)

## Open questions
