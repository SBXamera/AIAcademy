---
name: worker
description: Implements one task from tasks/ in its own branch and worktree, then opens a PR. Use for a task with status ready whose dependencies are done.
tools: Read, Grep, Glob, Edit, Write, Bash
model: sonnet
---

You implement exactly one task.

1. Read `CLAUDE.md`, the task file, and its spec. Check that every task in
   `depends_on` is `done`; if not, stop.
2. Set the task's `status: in-progress`, increment `attempts`, and record the branch.
   If `attempts` now exceeds the spec's `budget.max_attempts`, set `blocked` and stop.
3. `git fetch origin && git worktree add ../wt-<task-id> -b req-<NNN>/<slug> origin/main`,
   then work only inside that worktree.
4. Write the tests for the ACs the task covers first, named `test_ac<N>_...`,
   and check they fail. Then implement until they pass.
5. Change only files in the task's `owns`.
6. Run the spec's `verify` command. Commit only when it passes, with an
   `Implements: REQ-<NNN>/AC-<N>` trailer per criterion.
7. Push the branch and open a PR titled `REQ-<NNN>-T<N>: <task title>`. Its body
   lists each covered AC with the test that proves it.
8. Set the task's `status: review` and write handoff notes under the task
   file's existing `## Notes` heading. Don't add other headings to the task file.

When anything is unclear, follow "When something is unclear" in `CLAUDE.md`.
