# Phase 1: AI-native working

Copied from the course dashboard on 2026-12-15. Each concept has a "More" link
in the dashboard listing its exact checks; copy them in here when you can see them.

## Criteria (both measured over the last 14 days)

- [ ] **Uses AI daily in delivery:** at least 20 AI sessions on the course server
- [ ] **Delivers complete work:** at least 30 AI-written commits in the repo, and
      at least 70 % of all commits AI-written

Not yet checked: how the course recognizes an AI-written commit. Most likely
the `Co-Authored-By: Claude ...` trailer Claude Code adds to commits it makes.
Confirm this in the course instructions before making many commits. Commits you
make by hand count against the 70 %.

## Concepts (all must pass)

| Concept | Endpoint | Checks | Notes |
|---|---|---|---|
| Platform | `GET /health` | 0 of 3 | |
| Repo | your GitHub repo checked out at `/root/brain` | 0 of 4 | This kit is that repo |
| Install | `GET /install` | 0 of 3 | |
| Secrets | `GET /secrets` | 0 of 3 | Probably: secrets injected via environment, none committed. Kit has `.env.example`, gitignore, deny rules, gitleaks |
| Sessions | `GET /sessions` | 0 of 3 | Probably: Claude Code sessions run on the server are visible |

## Plan that meets both criteria honestly

Build the factory itself with the factory. Every piece is real work done in AI
sessions, with AI-written commits:

1. Session 1: `spec-checker` on `specs/REQ-001-task-claim.md`, answer its questions, approve it.
2. Sessions 2-4: `planner` → `worker` → `reviewer` on REQ-001. Merge.
3. Write REQ-002 onward (draft them with Claude, approve them yourself), for example:
   - REQ-002 task file format and parser
   - REQ-003 cost log per task (read session usage, append to `logs/costs.csv`)
   - REQ-004 a script that runs planner → workers → reviewer for one spec
   - REQ-005 worktree creation and cleanup per task
4. One spec a day keeps you comfortably above 20 sessions and 30 commits in 14 days.
