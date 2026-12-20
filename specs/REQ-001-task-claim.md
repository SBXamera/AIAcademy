---
id: REQ-001
title: Workers claim tasks atomically
status: in-progress
approved_by: Sam
priority: high
depends_on: []
owns:
  - factory/__init__.py
  - factory/queue.py
  - tests/test_queue_claim.py
  - pyproject.toml
budget:
  max_usd: 3.00
  max_attempts: 3
risk: low
verify: pytest tests/test_queue_claim.py -q
---

## Why
Several workers run at once. If two of them pick up the same task, they do the
work twice and their PRs conflict. Each task must have exactly one owner.

## Scope
- A function that claims the next ready task for a worker.
- A function that releases claims that have expired.

## Out of scope
- Task priorities or ordering beyond "oldest ready task first, then lowest id".
- Any network or database backend: tasks stay as files on disk.
- Retrying failed tasks.
- Changing a task's `status` field. Claiming and releasing touch only `.claim` files.
- Detecting dependency cycles. Tasks in a cycle are never ready, so never claimed.
- Validating or repairing task files beyond skipping unreadable ones (AC-9).
- The moment between creating a claim file and writing its JSON, when a
  concurrent `release_stale` sees it as invalid. Covered by a later spec (REQ-002).

## Interface

    # factory/queue.py
    @dataclass
    class Task:
        id: str
        created_at: datetime
        depends_on: list[str]
        status: str        # ready | in-progress | done | blocked

    def claim_next(queue_dir: Path, worker_id: str) -> Task | None
    def release_stale(queue_dir: Path, max_age_s: int = 3600,
                      now: datetime | None = None) -> list[str]

- Import path: `from factory.queue import Task, claim_next, release_stale`.
  `factory/__init__.py` is empty.
- A task is the file `<queue_dir>/<task_id>.json` holding the Task fields as
  JSON, with `created_at` as ISO-8601 UTC.
- A claim is the file `<queue_dir>/<task_id>.claim` holding JSON:
  `{"worker": str, "claimed_at": ISO-8601 UTC}`.
- A task is ready when its status is `ready`, every id in `depends_on` names a
  task file whose status is `done`, and it has no `.claim` file. A dependency
  with no task file, or with any other status, is not done.
- Order: oldest `created_at` first; equal `created_at` is ordered by `id`
  (string comparison, lowest first).
- `claim_next` tries the ready tasks in that order. If it loses the `O_EXCL`
  race for one, it tries the next. It returns `None` only when no ready task
  could be claimed.
- `worker_id` is any non-empty string. An empty string raises `ValueError`.
- `release_stale` measures age as `now - claimed_at`, where `now` defaults to
  the current UTC time. It does not use file modification times. A claim is
  stale when its age is strictly greater than `max_age_s`.
- Warnings go to `logging.getLogger("factory.queue")` at level WARNING.
- `now` must carry a timezone. `release_stale` raises `ValueError` for a
  `now` without one, before it reads or deletes any file.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given three ready tasks, `claim_next` returns the one with the oldest
  `created_at` and creates its `.claim` file.
- AC-2: Given one ready task and 20 worker processes calling `claim_next` at
  the same time, exactly one gets the task and the other 19 get `None`.
- AC-3: A task whose `depends_on` includes a task that isn't `done` is never claimed.
- AC-4: Given no ready tasks, `claim_next` returns `None` and creates no files.
- AC-5: `release_stale` deletes claims older than `max_age_s`, returns their
  task IDs, and leaves newer claims in place.
- AC-6: A `.claim` file that isn't valid JSON counts as stale: `release_stale`
  deletes it, returns its task ID and logs a warning, without raising.
- AC-7: Given 5 ready tasks and 5 worker processes calling `claim_next` at the
  same time, each process gets a different task and all 5 tasks have a `.claim` file.
- AC-8: Given two ready tasks with equal `created_at`, ids `T-b` and `T-a`,
  `claim_next` returns `T-a`.
- AC-9: Given a `.json` task file that isn't valid JSON, or lacks a Task field,
  and one valid ready task, `claim_next` returns the valid task, logs one
  warning naming the bad file, and doesn't raise.
- AC-10: A task whose `depends_on` names an id with no task file, or a task
  with status `blocked`, is never claimed.
- AC-11: A `.claim` file that is valid JSON but has a missing `claimed_at`, a
  `claimed_at` that isn't ISO-8601, or a `claimed_at` without a timezone,
  counts as stale: `release_stale` deletes it, returns its task ID and logs a
  warning, without raising.
- AC-12: With `max_age_s=60` and a fixed `now`, a claim exactly 60 s old is
  kept and a claim 61 s old is released.
- AC-13: `release_stale` deletes the `.claim` file of a `done` task when it is
  stale, and leaves every `.json` file byte-for-byte unchanged.
- AC-14: Given a `queue_dir` that doesn't exist, `claim_next` returns `None`,
  `release_stale` returns `[]`, neither raises, and neither creates the directory.
- AC-15: `claim_next(queue_dir, "")` raises `ValueError` and creates no files.
- AC-16: Given a fresh valid claim, `release_stale(queue_dir, now=<datetime
  without timezone>)` raises `ValueError` and the claim file still exists.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Atomic claim via `os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)`; no lock libraries.
- Must work on Linux. Windows isn't required.
- `pyproject.toml` holds only the pytest setting `pythonpath = ["."]` under
  `[tool.pytest.ini_options]`, so test processes can import `factory`. No build
  system, no dependencies.
- Multi-process tests use `multiprocessing` from the standard library.

## Decisions
- 2026-12-15: One claim file per task instead of one lock file for the queue, so
  that a crashed worker blocks only its own task.
- 2026-12-20: Claiming creates only the `.claim` file and leaves the task's
  `status` unchanged, so a claim stays one atomic step. (Sam, readiness check)
- 2026-12-20: A worker that loses the race for a task tries the next ready one,
  so parallel workers don't return empty-handed while work remains. (Sam)
- 2026-12-20: Ties on `created_at` are broken by `id`. (Sam)
- 2026-12-20: Unreadable task files are skipped with a warning, not raised, so
  one bad file doesn't stop the queue. (Sam)
- 2026-12-20: A missing or `blocked` dependency counts as not done. (Sam)
- 2026-12-20: Claims with unusable timestamps count as stale, like invalid
  JSON. Age comes from `claimed_at`, never from file times. (Sam)
- 2026-12-20: Stale means strictly older than `max_age_s`. Tests pass `now`
  instead of sleeping or patching the clock. (Sam)
- 2026-12-20: `release_stale` deletes only `.claim` files, also for `done`
  tasks; it never edits a task file. (Sam)
- 2026-12-20: A missing `queue_dir` is an empty queue, not an error. (Sam)
- 2026-12-20: `pyproject.toml` is added to `owns` for the pytest import path. (Sam)
- 2026-12-20: Empty `worker_id` raises `ValueError`; `factory/__init__.py` is empty. (Sam)
- 2026-12-20: A `now` without a timezone raises `ValueError` (AC-16). The first
  review found that it made `release_stale` delete every claim. Rejecting it
  is safer than guessing a timezone. (Sam, after review of PR #4)

## Open questions
