---
id: REQ-001
title: Workers claim tasks atomically
status: draft
approved_by:
priority: high
depends_on: []
owns:
  - factory/__init__.py
  - factory/queue.py
  - tests/test_queue_claim.py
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
- Task priorities or ordering beyond "oldest ready task first".
- Any network or database backend: tasks stay as files on disk.
- Retrying failed tasks.

## Interface

    @dataclass
    class Task:
        id: str
        created_at: datetime
        depends_on: list[str]
        status: str        # ready | in-progress | done | blocked

    def claim_next(queue_dir: Path, worker_id: str) -> Task | None
    def release_stale(queue_dir: Path, max_age_s: int = 3600) -> list[str]

- A task is the file `<queue_dir>/<task_id>.json` holding the Task fields as
  JSON, with `created_at` as ISO-8601 UTC.
- A claim is the file `<queue_dir>/<task_id>.claim` holding JSON:
  `{"worker": str, "claimed_at": ISO-8601 UTC}`.
- A task is ready when its status is `ready`, every task in `depends_on` has
  status `done`, and it has no `.claim` file.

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

## Constraints
- Python 3.11, standard library only.
- Atomic claim via `os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)`; no lock libraries.
- Must work on Linux. Windows isn't required.

## Decisions
- 2026-12-15: One claim file per task instead of one lock file for the queue, so
  that a crashed worker blocks only its own task.

## Open questions
