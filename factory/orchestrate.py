"""Run one spec's tasks, from plan to pull requests awaiting merge (REQ-007).

    python -m factory.orchestrate REQ-NNN [--dry-run]

Exit codes: 0 ok, 2 the spec can't be run, 3 budget used up, 4 a person is needed.
"""
from __future__ import annotations

import dataclasses
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from factory import agents
from factory.frontmatter import Spec, TaskFile, read_spec, read_task_files

MIN_REMAINING = Decimal("0.15")
TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
TASK_STATES = ("building", "review", "awaiting_merge", "blocked", "needs_human")


class Stop(Exception):
    """End the run with this exit code."""

    def __init__(self, code: int):
        super().__init__(code)
        self.code = code


def run_command(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """The one place external commands (git, the GitHub CLI) are started."""
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    except OSError as e:
        return subprocess.CompletedProcess(args, 127, "", str(e))


def gh() -> str:
    return os.environ.get("FACTORY_GH", "gh")


def fail(message: str, code: int) -> Stop:
    print(message, file=sys.stderr if code == 2 else sys.stdout)
    return Stop(code)


def check(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """Run a command that must succeed; otherwise print it and stop with 4."""
    r = run_command(args, cwd)
    if r.returncode != 0:
        print(f"command failed ({r.returncode}): {' '.join(args)}", file=sys.stderr)
        if r.stderr:
            print(r.stderr, file=sys.stderr)
        if r.stdout:
            print(r.stdout, file=sys.stderr)
        raise Stop(4)
    return r


def remaining_usd(max_usd: float, spent: float) -> Decimal:
    """max_usd - spent, rounded down to whole cents."""
    return (Decimal(str(max_usd)) - Decimal(str(spent))).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


@dataclass
class Context:
    root: Path
    spec_id: str
    spec: Spec
    spec_path: str          # relative, e.g. specs/REQ-007-orchestrator.md
    origin: Path            # temporary checkout of origin/main
    tasks: list[TaskFile]
    state: dict
    cost_log: Path

    @property
    def nnn(self) -> str:
        return self.spec_id[4:]

    @property
    def state_path(self) -> Path:
        return self.root / ".factory" / f"{self.spec_id}.json"

    def save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")


def budget_cap(ctx: Context) -> Decimal:
    """The budget check. Call it before anything is created or written.

    Raises Stop(3) when less than 0.15 USD is left; otherwise returns what is
    left, rounded down to cents, to pass to run_logged_agent as the cap.
    """
    remaining = remaining_usd(ctx.spec.max_usd, read_spent(ctx.cost_log, ctx.spec_id))
    if remaining < MIN_REMAINING:
        print(f"budget used up: {remaining} USD left of {ctx.spec.max_usd}")
        raise Stop(3)
    return remaining


def run_logged_agent(ctx: Context, agent: str, prompt: str, cwd: Path,
                     task: str, attempt: int, cap: Decimal) -> agents.AgentResult:
    """Every agent run goes through here: run at the cap, log one cost row.

    The caller gets cap from budget_cap() first. Timeout and invalid_output
    are logged at the cap. Raises Stop(3) after logging when the agent stops on
    its budget. Returns the result otherwise, including ok=False results; the
    caller decides what they mean.
    """
    cap_usd = float(cap)
    result = agents.run_agent(agent, prompt, cwd, cap_usd)
    logged = result
    if result.reason in ("timeout", "invalid_output"):
        logged = dataclasses.replace(result, cost_usd=cap_usd)
    agents.append_cost(ctx.cost_log, ctx.spec_id, task, agent, attempt, logged)
    if result.reason == "error_max_budget_usd":
        print(f"{agent} stopped on its budget cap")
        raise Stop(3)
    return result


# ------------------------------------------------------------------ reading

def find_spec(tree: Path, spec_id: str) -> Path:
    matches = sorted((tree / "specs").glob(f"{spec_id}-*.md")) if (tree / "specs").is_dir() else []
    if len(matches) != 1:
        raise fail(f"{spec_id}: expected exactly one specs/{spec_id}-*.md, found {len(matches)}", 2)
    return matches[0]


def load_spec(tree: Path, spec_id: str) -> tuple[Spec, Path]:
    path = find_spec(tree, spec_id)
    try:
        spec = read_spec(path)
    except (ValueError, OSError) as e:
        raise fail(f"cannot read {path.name}: {e}", 2) from None
    if spec.status not in ("approved", "in-progress"):
        raise fail(f"{spec_id}: status is {spec.status!r}, must be approved or in-progress", 2)
    if not math.isfinite(spec.max_usd) or spec.max_usd <= 0:
        raise fail(f"{spec_id}: budget.max_usd must be a finite number above 0", 2)
    return spec, path


def load_tasks(tree: Path, spec_id: str) -> list[TaskFile]:
    try:
        return read_task_files(tree / "tasks", spec_id)
    except (ValueError, OSError) as e:
        raise fail(f"cannot read task files: {e}", 2) from None


def load_state(root: Path, spec_id: str) -> dict:
    path = root / ".factory" / f"{spec_id}.json"
    if not path.exists():
        return {"tasks": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        ok = isinstance(state, dict) and isinstance(state.get("tasks"), dict) and all(
            isinstance(v, dict) for v in state["tasks"].values())
    except (ValueError, OSError) as e:
        raise fail(f"cannot read {path}: {e}", 2) from None
    if not ok:
        raise fail(f"{path}: expected {{\"tasks\": {{<task-id>: {{...}}}}}}", 2)
    for task_id, entry in state["tasks"].items():
        if entry.get("state", "") not in ("",) + TASK_STATES:
            raise fail(f"{path}: unknown state {entry['state']!r} for {task_id}; "
                       f"expected one of {', '.join(TASK_STATES)}", 2)
    return state


def check_attempts(path: Path, task_id: str, entry: dict) -> None:
    attempts = entry.get("attempts", 0)
    if isinstance(attempts, bool) or not isinstance(attempts, int):
        raise fail(f"{path}: attempts of {task_id} must be a whole number", 2)


def read_spent(cost_log: Path, spec_id: str) -> float:
    try:
        return agents.spent_usd(cost_log, spec_id)
    except (ValueError, OSError) as e:
        raise fail(f"cannot read {cost_log}: {e}", 2) from None


# ------------------------------------------------------------------ planning

def plan(ctx: Context) -> None:
    """Step 3: no tasks on origin/main. Always ends the run (exit 4)."""
    root, nnn = ctx.root, ctx.nnn
    branch = f"req-{nnn}/plan"
    folder = root.parent / f"wt-{ctx.spec_id}-plan"

    r = check([gh(), "pr", "list", "--head", branch, "--state", "open", "--json", "url"], root)
    try:
        prs = json.loads(r.stdout or "[]")
    except ValueError:
        print(f"cannot read the answer of gh pr list: {r.stdout!r}", file=sys.stderr)
        raise Stop(4) from None
    if prs:
        print(f"plan PR is open, merge it first: {prs[0].get('url', '')}")
        raise Stop(4)

    branch_exists = run_command(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], root).returncode == 0
    if branch_exists or folder.exists():
        print(f"left over from an earlier run: branch {branch}, folder {folder}")
        print("remove them yourself if you don't need them:")
        print(f"  git worktree remove {folder}")
        print(f"  git branch -D {branch}")
        raise Stop(4)

    cap = budget_cap(ctx)  # before anything is created
    check(["git", "worktree", "add", str(folder), "-b", branch, "origin/main"], root)
    prompt = (f"Plan spec {ctx.spec_id}. The spec file is {ctx.spec_path}. "
              f"Write the task files under tasks/ in this worktree.")
    result = run_logged_agent(ctx, "planner", prompt, folder, "plan", 0, cap)
    if not result.ok:
        print(f"planner failed ({result.reason}): {result.text}")
        raise Stop(4)
    try:
        written = read_task_files(folder / "tasks", ctx.spec_id)
    except (ValueError, OSError) as e:
        print(f"planner wrote a task file that can't be read: {e}")
        raise Stop(4) from None
    if not written:
        print(f"planner wrote no task file. Its final text:\n{result.text}")
        raise Stop(4)

    check(["git", "add", "specs", "tasks"], folder)
    check(["git", "commit", "-m", f"{ctx.spec_id}: plan tasks\n\n{TRAILER}"], folder)
    check(["git", "push", "-u", "origin", branch], folder)
    r = check([gh(), "pr", "create", "--head", branch, "--base", "main",
               "--title", f"{ctx.spec_id}: plan tasks",
               "--body", f"Task plan for {ctx.spec_id}, written by the planner agent.\n\n"
                         "🤖 Generated with [Claude Code](https://claude.com/claude-code)"], folder)
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    print(f"plan PR opened, merge it first: {lines[-1].strip() if lines else '(no URL printed)'}")
    raise Stop(4)


# ------------------------------------------------------------------ building

VERDICTS = ("APPROVE", "CHANGES REQUESTED", "NEEDS HUMAN")


def verdict_of(review: str) -> str:
    """The last non-empty line, trimmed and compared exactly; else NEEDS HUMAN."""
    lines = [ln.strip() for ln in review.splitlines() if ln.strip()]
    return lines[-1] if lines and lines[-1] in VERDICTS else "NEEDS HUMAN"


def entry_of(ctx: Context, task_id: str) -> dict:
    entry = ctx.state["tasks"].setdefault(task_id, {})
    for key, default in (("attempts", 0), ("state", ""), ("pr_url", ""), ("verdict", ""), ("review_file", "")):
        entry.setdefault(key, default)
    check_attempts(ctx.state_path, task_id, entry)
    return entry


def task_class(t: TaskFile, entry: dict, merged: set[str]) -> str:
    """done, awaiting_merge, blocked, needs_human, or buildable."""
    state = entry.get("state", "")
    if t.status == "done" or t.id in merged:
        return "done"
    if state in ("awaiting_merge", "blocked", "needs_human"):
        return state
    if t.status == "blocked" and state != "building":  # a person's `building` wins
        return "blocked"
    return "buildable"


def classify(ctx: Context, merged: set[str]) -> dict[str, str]:
    return {t.id: task_class(t, ctx.state["tasks"].get(t.id, {}), merged) for t in ctx.tasks}


def check_merges(ctx: Context) -> set[str]:
    """Step 4: ask GitHub about every task waiting for a merge. Returns merged ids."""
    merged: set[str] = set()
    for t in ctx.tasks:
        entry = ctx.state["tasks"].get(t.id, {})
        if t.status == "done" or entry.get("state") != "awaiting_merge":
            continue
        url = entry.get("pr_url", "")
        if not url:
            print(f"{t.id} is awaiting_merge but the state file has no PR URL")
            entry_of(ctx, t.id)["state"] = "needs_human"
            ctx.save_state()
            continue
        r = check([gh(), "pr", "view", url, "--json", "state"], ctx.root)
        try:
            pr_state = json.loads(r.stdout).get("state", "")
        except (ValueError, AttributeError):
            print(f"cannot read the answer of gh pr view {url}: {r.stdout!r}", file=sys.stderr)
            raise Stop(4) from None
        if pr_state == "MERGED":
            merged.add(t.id)
        elif pr_state == "CLOSED":
            print(f"{t.id}: {url} was closed without a merge")
            entry_of(ctx, t.id)["state"] = "needs_human"
            ctx.save_state()
    return merged


def open_prs(ctx: Context, branch: str) -> list[str]:
    r = check([gh(), "pr", "list", "--head", branch, "--state", "open", "--json", "url"], ctx.root)
    try:
        return [p["url"] for p in json.loads(r.stdout or "[]")]
    except (ValueError, KeyError, TypeError):
        print(f"cannot read the answer of gh pr list: {r.stdout!r}", file=sys.stderr)
        raise Stop(4) from None


def save_text(ctx: Context, name: str, text: str) -> str:
    folder = ctx.root / ".factory" / ctx.spec_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return f".factory/{ctx.spec_id}/{name}"


def worker_prompt(ctx: Context, t: TaskFile, entry: dict, branch: str, attempt: int,
                  pr_url: str | None, merged_deps: list[str]) -> str:
    lines = [f"Implement task {t.id}. Read the task file tasks/{t.id}.md and the spec file "
             f"{ctx.spec_path} from origin/main (git fetch origin, then git show origin/main:<path>).",
             f"Use the branch named in the prompt: {branch}",
             f"This is attempt {attempt}; write this attempt number given in the prompt into the task file."]
    for dep in merged_deps:
        lines.append(f"Dependency {dep}: its pull request is merged (its task file may not say done yet).")
    if pr_url:
        lines.append(f"Rework mode: the open pull request is {pr_url}. Reuse its branch and do not open a new PR.")
        review = ""
        if entry["review_file"]:
            try:
                review = (ctx.root / entry["review_file"]).read_text(encoding="utf-8")
            except OSError:
                review = ""
        if review:
            lines.append("Address this review:\n\n" + review)
        else:
            lines.append("No review exists yet; work from the PR and the task file.")
    return "\n".join(lines)


def has_saved_review(root: Path, entry: dict) -> bool:
    """True when a review was saved with a verdict: it can be posted without a reviewer run."""
    rf = entry.get("review_file")
    return bool(entry.get("verdict") in VERDICTS and rf and (root / rf).is_file())


def build_task(ctx: Context, t: TaskFile, merged: set[str]) -> None:
    """Step 6 for one task: worker, reviewer, rework, until it reaches a gate."""
    branch = f"req-{ctx.nnn}/{t.id.lower()}"
    entry = entry_of(ctx, t.id)
    max_attempts = ctx.spec.max_attempts

    def stop_with(state: str) -> None:
        entry["state"] = state
        ctx.save_state()

    def post_and_act(pr_url: str, review_file: str, verdict: str) -> bool:
        """Post the saved review, then act on its verdict. True: this task is finished for now."""
        check([gh(), "pr", "comment", pr_url, "--body-file", str(ctx.root / review_file)], ctx.root)
        if verdict == "APPROVE":
            stop_with("awaiting_merge")
            return True
        if verdict == "NEEDS HUMAN":
            stop_with("needs_human")
            return True
        stop_with("building")  # CHANGES REQUESTED: rework next, even if the run stops now
        return False

    while True:
        urls = open_prs(ctx, branch)
        if entry["state"] == "review":
            if not urls:
                print(f"{t.id} was in review but has no open PR on {branch}")
                return stop_with("needs_human")
            attempt = entry["attempts"]
            pr_url = urls[0]
            if has_saved_review(ctx.root, entry):
                # A run stopped after saving the review but before posting it.
                if post_and_act(pr_url, entry["review_file"], entry["verdict"]):
                    return
                if entry["state"] == "review":  # cannot happen; never loop on the same review
                    return stop_with("needs_human")
                continue
        else:
            attempt = entry["attempts"] + 1
            if attempt > max_attempts:
                print(f"{t.id}: {max_attempts} attempts used up")
                return stop_with("blocked")
            cap = budget_cap(ctx)
            entry["attempts"], entry["state"] = attempt, "building"
            ctx.save_state()
            merged_deps = [d for d in t.depends_on if d in merged
                           and next((x.status for x in ctx.tasks if x.id == d), "") != "done"]
            prompt = worker_prompt(ctx, t, entry, branch, attempt, urls[0] if urls else None, merged_deps)
            result = run_logged_agent(ctx, "worker", prompt, ctx.root, t.id, attempt, cap)
            if not result.ok:
                print(f"{t.id}: worker failed ({result.reason}): {result.text}")
                save_text(ctx, f"{t.id}-worker-{attempt}.md", result.text)
                return stop_with("needs_human")
            urls = open_prs(ctx, branch)
            if not urls:
                print(f"{t.id}: the worker opened no PR on {branch}")
                save_text(ctx, f"{t.id}-worker-{attempt}.md", result.text)
                return stop_with("needs_human")
            pr_url = urls[0]

        cap = budget_cap(ctx)
        entry["state"], entry["pr_url"], entry["verdict"] = "review", pr_url, ""
        ctx.save_state()
        prompt = (f"Review the pull request {pr_url}. The task file is tasks/{t.id}.md "
                  f"and the spec file is {ctx.spec_path}.")
        result = run_logged_agent(ctx, "reviewer", prompt, ctx.root, t.id, attempt, cap)
        if not result.ok:
            print(f"{t.id}: reviewer failed ({result.reason}): {result.text}")
            return stop_with("needs_human")
        review_file = save_text(ctx, f"{t.id}-review-{attempt}.md", result.text)
        verdict = verdict_of(result.text)
        entry["review_file"], entry["verdict"] = review_file, verdict
        ctx.save_state()
        if post_and_act(pr_url, review_file, verdict):
            return


def print_summary(ctx: Context, merged: set[str]) -> int:
    """Step 9. Returns the exit code: 4 when any task needs a person."""
    code = 0
    for t in ctx.tasks:
        entry = ctx.state["tasks"].get(t.id, {})
        cls = task_class(t, entry, merged)
        label = cls if cls != "buildable" else (entry.get("state") or t.status)
        if label in ("blocked", "needs_human"):
            code = 4
        print(f"{t.id} {label} {entry.get('pr_url', '')}".rstrip())
    return code


def build_tasks(ctx: Context) -> int:
    """Steps 4 to 6 and 9. Returns the exit code."""
    merged: set[str] = set()
    try:
        merged = check_merges(ctx)
        while True:
            cls = classify(ctx, merged)
            ready = [t for t in ctx.tasks if cls[t.id] == "buildable"
                     and all(cls.get(d) == "done" for d in t.depends_on)]
            if not ready:
                break
            build_task(ctx, ready[0], merged)
    finally:
        code = print_summary(ctx, merged)
    return code


# ------------------------------------------------------------------ run

def next_step(tasks: list[TaskFile], state: dict, max_attempts: int, path: Path) -> str:
    root = path.parent.parent
    """For --dry-run: the next build step from local files only."""
    entries = state["tasks"]
    cls = {t.id: task_class(t, entries.get(t.id, {}), set()) for t in tasks}
    for t in tasks:
        if cls[t.id] == "buildable" and all(cls.get(d) == "done" for d in t.depends_on):
            e = entries.get(t.id, {})
            check_attempts(path, t.id, e)
            if e.get("state") == "review":
                if has_saved_review(root, e):
                    return f"post the saved review of {t.id} and act on its verdict (if its PR is open)"
                return f"run the reviewer on {t.id} (if its PR is open)"
            attempt = e.get("attempts", 0) + 1
            if attempt > max_attempts:
                return f"mark {t.id} blocked (attempt {attempt} is over the limit of {max_attempts})"
            return f"run the worker on {t.id} as attempt {attempt}"
    return "no task is ready to build (waiting for merges or a person)"


def dry_run(root: Path, spec_id: str) -> int:
    spec, _ = load_spec(root, spec_id)
    tasks = load_tasks(root, spec_id)
    state = load_state(root, spec_id)
    spent = read_spent(root / "logs" / "costs.csv", spec_id)
    left = remaining_usd(spec.max_usd, spent)
    step = (next_step(tasks, state, spec.max_attempts,
                      root / ".factory" / f"{spec_id}.json")
            if tasks else "run the planner and open a plan PR")
    print(f"next step: {step}")
    print(f"remaining budget: {left} USD")
    print("dry run: GitHub and origin/main were not checked")
    return 0


def execute(root: Path, spec_id: str) -> int:
    folder = Path(tempfile.mkdtemp())
    try:
        check(["git", "fetch", "origin"], root)
        check(["git", "worktree", "add", "--detach", str(folder), "origin/main"], root)
        spec, spec_file = load_spec(folder, spec_id)
        ctx = Context(
            root=root, spec_id=spec_id, spec=spec,
            spec_path=spec_file.relative_to(folder).as_posix(), origin=folder,
            tasks=load_tasks(folder, spec_id), state=load_state(root, spec_id),
            cost_log=root / "logs" / "costs.csv")
        read_spent(ctx.cost_log, spec_id)
        if not ctx.tasks:
            plan(ctx)
        return build_tasks(ctx)
    finally:
        run_command(["git", "worktree", "remove", "--force", str(folder)], root)
        shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    dry = "--dry-run" in argv
    ids = [a for a in argv if a != "--dry-run"]
    if len(ids) != 1 or not re.fullmatch(r"REQ-[0-9]{3}", ids[0]):
        print("usage: python -m factory.orchestrate REQ-NNN [--dry-run]", file=sys.stderr)
        return 2
    spec_id = ids[0]
    for stream in (sys.stdout, sys.stderr):  # agent text may not fit the console's encoding
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    root = Path.cwd()
    try:
        if dry:
            return dry_run(root, spec_id)
        lock = root / ".factory" / f"{spec_id}.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            print(f"{lock} exists: another run may be going. If not, delete the lock and run again.")
            return 4
        try:
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return execute(root, spec_id)
        finally:
            try:
                lock.unlink()
            except OSError:
                pass
    except Stop as stop:
        return stop.code


if __name__ == "__main__":
    sys.exit(main())
