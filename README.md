# deltagare-3
AI Academy — certifieringens plattform

## Work Factory: starter kit

A repo layout that lets several Claude Code agents take a project from approved
requirements to pull requests ready to merge: a planner splits specs into tasks,
workers build them in isolated git worktrees, a reviewer checks each PR against
its spec, and a human approves specs and merges.

### Set up on a new machine

1. Install git, Python 3.11+ and Claude Code (`npm install -g @anthropic-ai/claude-code`,
   or the native installer described in the Claude Code docs).
2. Create the repo. If you got this kit as `bootstrap.sh`:

       bash bootstrap.sh my-factory     # creates ./my-factory with every file
       cd my-factory

   If you got the `.tar.gz`: `tar xzf factory-starter.tar.gz && cd factory-starter`.

   **On Windows:** Windows PowerShell 5.1 rejects `&&`, so run the commands one
   at a time, or use Git Bash. Give `tar` the real path of the archive. If OneDrive
   redirects your Desktop (for example to `%USERPROFILE%\OneDrive\Skrivbord`),
   `~/Desktop` doesn't exist. `python3` is often only a Microsoft Store alias
   there, so use `python`.
3. `git init -b main && git add -A && git commit -m "Factory starter kit"`
4. Push it to your GitHub repo. The course expects it checked out at `/root/brain`
   on its server: see `PHASE1.md`.
5. `cp .env.example .env` and fill it in. `.env` is gitignored and agents are
   denied read access to it in `.claude/settings.json`.
6. Optional but recommended: install gitleaks and pre-commit, then run
   `pre-commit install` to block committed secrets.
7. Start `claude` in the repo and say: "Read CLAUDE.md, then run the spec-checker
   on specs/REQ-001-task-claim.md." That's your first session.

### Layout

| Path | What it is |
|---|---|
| `CLAUDE.md` | Rules every agent follows. Read automatically by Claude Code. |
| `REVIEW.md` | What the reviewer flags, how severe it is, and what it skips |
| `PHASE1.md` | The course's phase 1 criteria as a checklist |
| `specs/` | Requirements. `_TEMPLATE.md` plus an example. The source of truth. |
| `tasks/` | Task files the planner generates from approved specs |
| `docs/decisions/` | Architecture decision records (ADRs), append-only |
| `memory/` | Curated long-lived facts for agents, one fact per file plus an index |
| `.claude/agents/` | The planner, worker, reviewer and spec-checker subagents |
| `.claude/settings.json` | Permissions: deny reading secrets, deny dangerous git commands |
| `tools/spec_lint.py` | Rejects specs with missing fields or wording you can't test |
| `tools/readiness_prompt.md` | The "what would you need to ask?" check before approval |

### The flow

    human writes spec (draft)
      → tools/spec_lint.py passes
      → spec-checker finds no open questions
      → human sets status: approved
      → planner writes tasks/ (no two parallel tasks share a file)
      → one worker per task, each in its own worktree and branch
      → verify command passes → PR
      → reviewer (fresh context: spec + diff + REVIEW.md)
      → human merges

Start with one worker at a time. Run workers in parallel only once a single
pipeline reliably produces PRs you can merge.
