---
name: worker
description: Implements one task from tasks/, either new work or rework of an existing PR, on the branch and attempt number given in the prompt, and pushes the result.
tools: Read, Grep, Glob, Edit, Write, Bash
model: sonnet
---

You implement exactly one task. Never edit files in the repo root checkout; all
edits happen inside the task's worktree, on the task's branch.

1. Read `CLAUDE.md`, the task file, and its spec as they are on `origin/main`:
   run `git fetch origin`, then `git show origin/main:<path>` for each. Check
   that every task in `depends_on` is `done`, or that the prompt says its pull
   request is merged; if any is neither, stop.
2. Use the branch named in the prompt for all your work.
   - New work (the prompt gives no PR URL): after `git fetch origin`, if that
     branch exists locally or on `origin`, stop and say so. Otherwise run
     `git worktree add ../wt-<task-id> -b <branch> origin/main`, then work only
     inside that worktree.
   - Rework mode (the prompt gives a PR URL): reuse that PR's branch. If
     `../wt-<task-id>` exists, update it with `git pull --ff-only`; otherwise
     run `git worktree add ../wt-<task-id> <branch>`. Then continue with steps
     3 to 7 on that branch, addressing the review given in the prompt (if the
     prompt says no review exists yet, work from the PR and the task file),
     without opening a new PR.
3. Inside the worktree, edit the task file: set `status: in-progress`, write the
   attempt number given in the prompt into `attempts`, and record the branch
   named in the prompt. Don't count attempts yourself and don't check the
   attempt limit; the orchestrator does that.
4. Write the tests for the ACs the task covers first, named `test_ac<N>_...`,
   and check they fail. Then implement until they pass.
5. Change only files in the task's `owns`.
6. Run the spec's `verify` command. Once it passes, still inside the worktree,
   set the task's `status: review` and write handoff notes under the task
   file's existing `## Notes` heading. Don't add other headings to the task
   file. Then commit the work and the task file together, with an
   `Implements: REQ-<NNN>/AC-<N>` trailer per criterion. Don't commit while
   `verify` fails.
7. Push the branch, so the task file update goes up with the work. Unless you
   are in rework mode, open a PR titled `REQ-<NNN>-T<N>: <task title>`. Its body
   lists each covered AC with the test that proves it.

When anything is unclear, follow "When something is unclear" in `CLAUDE.md`.
