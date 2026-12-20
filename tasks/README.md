# Tasks

The planner writes one file per task here: `REQ-<NNN>-T<N>.md`. A task is small
enough for one worker session.

    ---
    id: REQ-001-T1
    spec: REQ-001
    covers: [AC-1, AC-3, AC-4]     # which acceptance criteria this task delivers
    owns:                          # a subset of the spec's owns
      - factory/queue.py
      - tests/test_queue_claim.py
    depends_on: []                 # other task ids
    status: ready                  # ready | in-progress | review | done | blocked
    attempts: 0
    branch:                        # set by the worker
    ---

    ## Notes
    Handoff for the next agent. Deleted when the task is done.

Rules for the planner:
- Every AC of the spec is covered by exactly one task.
- Tasks that can run at the same time have no file in common in `owns`.
  If they would, make one depend on the other.
