# 0001: Specs, tasks and memory are files in the repo

- Date: 2026-12-15
- Status: accepted

## Context
Agents need shared state: what to build, who is building what, and what was
learned. A database or issue tracker adds a service to run and secure.

## Decision
Keep specs, tasks, decisions and memory as Markdown files in git.

## Consequences
- Every change to the plan is versioned and reviewable like code.
- Agents read and write them with the tools they already have.
- Concurrent writes to the same task file need care: see REQ-001.
- Doesn't scale to hundreds of parallel workers. Revisit if needed.
