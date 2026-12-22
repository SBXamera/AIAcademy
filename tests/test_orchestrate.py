"""Tests for factory.orchestrate (REQ-007).

Every external effect goes through the fakes below: ``FakeCommands`` replaces
``factory.orchestrate.run_command`` and ``FakeAgents`` replaces
``factory.agents.run_agent``. Both record every call. REQ-007-T2 reuses the
``world`` fixture and adds the AC-13 check over ``world.commands.calls``.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from factory import agents, orchestrate
from factory.agents import AgentResult


# ---------------------------------------------------------------- fixtures

def spec_text(spec_id="REQ-007", status="approved", max_usd="1.00", max_attempts=3):
    return (
        f"---\nid: {spec_id}\ntitle: Test spec\nstatus: {status}\napproved_by: Sam\n"
        f"priority: high\ndepends_on: []\nowns:\n  - factory/orchestrate.py\n"
        f"budget:\n  max_usd: {max_usd}\n  max_attempts: {max_attempts}\n"
        f"risk: high\nverify: pytest tests -q\n---\n\n## Why\nx\n"
    )


def task_text(spec_id, n, status="ready", depends_on=(), attempts=0, branch=""):
    deps = "[" + ", ".join(depends_on) + "]"
    return (
        f"---\nid: {spec_id}-T{n}\nspec: {spec_id}\ncovers: [AC-1]\nowns:\n  - a.py\n"
        f"depends_on: {deps}\nstatus: {status}\nattempts: {attempts}\nbranch: {branch}\n---\n\n## Notes\n"
    )


def write_tree(folder: Path, spec_id="REQ-007", status="approved", max_usd="1.00",
               tasks=None, max_attempts=3):
    """tasks: list of (n, status, depends_on, attempts)."""
    (folder / "specs").mkdir(parents=True, exist_ok=True)
    (folder / "specs" / f"{spec_id}-thing.md").write_text(
        spec_text(spec_id, status, max_usd, max_attempts), encoding="utf-8")
    for n, st, deps, attempts in tasks or []:
        (folder / "tasks").mkdir(exist_ok=True)
        (folder / "tasks" / f"{spec_id}-T{n}.md").write_text(
            task_text(spec_id, n, st, deps, attempts), encoding="utf-8")


def done(args=(), stdout="", rc=0, stderr=""):
    return subprocess.CompletedProcess(list(args), rc, stdout, stderr)


ALL_CALLS: list[tuple[list[str], Path]] = []  # every FakeCommands call of the current test (AC-13)


class FakeCommands:
    """Records every run_command call; returns scripted results.

    ``on(prefix, result)`` answers any command whose first words equal
    ``prefix``; the latest matching rule wins. A result is a CompletedProcess
    or a callable ``(args, cwd) -> CompletedProcess``. Unscripted commands
    succeed with empty output. ``git worktree add --detach <dir> origin/main``
    fills <dir> from ``origin_dir`` (the test fixture for origin/main).
    """

    def __init__(self, origin_dir: Path):
        self.origin_dir = origin_dir
        self.calls: list[tuple[list[str], Path]] = []
        self.rules: list[tuple[tuple[str, ...], object]] = []

    def on(self, prefix, result):
        self.rules.append((tuple(prefix.split()) if isinstance(prefix, str) else tuple(prefix), result))

    def names(self):
        return [" ".join(a) for a, _ in self.calls]

    def index(self, prefix):
        for i, n in enumerate(self.names()):
            if n.startswith(prefix):
                return i
        return -1

    def __call__(self, args, cwd):
        args = list(args)
        self.calls.append((args, Path(cwd)))
        ALL_CALLS.append((args, Path(cwd)))
        for prefix, result in reversed(self.rules):
            if tuple(args[:len(prefix)]) == prefix:
                return result(args, cwd) if callable(result) else result
        if args[:4] == ["git", "worktree", "add", "--detach"]:
            shutil.copytree(self.origin_dir, args[4], dirs_exist_ok=True)
        elif args[:3] == ["git", "worktree", "add"] and "-b" in args:
            Path(args[3]).mkdir(parents=True, exist_ok=True)
        elif args[:3] == ["gh", "pr", "list"]:
            return done(args, "[]")
        elif args[:3] == ["git", "rev-parse", "--verify"]:
            return done(args, rc=1)
        return done(args)


class FakeAgents:
    """Records every run_agent call as a dict; returns scripted results.

    ``script(agent, *results)`` queues results per agent (a result may be a
    callable ``(call) -> AgentResult`` so it can write files). Unscripted
    agents return an ok result with text ``"done"`` and cost 0.10.
    """

    def __init__(self):
        self.calls: list[dict] = []
        self.queues: dict[str, list] = {}

    def script(self, agent, *results):
        self.queues.setdefault(agent, []).extend(results)

    def __call__(self, agent, prompt, cwd, max_budget_usd, timeout_s=1800, command=None):
        call = {"agent": agent, "prompt": prompt, "cwd": Path(cwd), "cap": max_budget_usd}
        self.calls.append(call)
        q = self.queues.get(agent)
        r = q.pop(0) if q else AgentResult(True, "done", 0.10, "success", 0)
        return r(call) if callable(r) else r

    def of(self, agent):
        return [c for c in self.calls if c["agent"] == agent]


class World:
    def __init__(self, root, origin, commands, fake_agents):
        self.root, self.origin = root, origin
        self.commands, self.agents = commands, fake_agents

    def run(self, *argv):
        return orchestrate.main(list(argv))

    @property
    def cost_log(self):
        return self.root / "logs" / "costs.csv"

    def log_cost(self, spec, cost, task="REQ-007-T1", attempt=1):
        agents.append_cost(self.cost_log, spec, task, "worker", attempt,
                           AgentResult(True, "", cost, "success", 0))

    def cost_rows(self):
        if not self.cost_log.exists():
            return []
        return self.cost_log.read_text(encoding="utf-8").splitlines()[1:]

    def state_file(self, spec="REQ-007"):
        return self.root / ".factory" / f"{spec}.json"

    def write_state(self, tasks, spec="REQ-007"):
        self.state_file(spec).parent.mkdir(exist_ok=True)
        self.state_file(spec).write_text(json.dumps({"tasks": tasks}), encoding="utf-8")

    def files(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = tmp_path / "work" / "repo"
    root.mkdir(parents=True)
    origin = tmp_path / "origin"
    origin.mkdir()
    write_tree(origin)
    write_tree(root)
    monkeypatch.chdir(root)
    monkeypatch.delenv("FACTORY_GH", raising=False)
    commands = FakeCommands(origin)
    fake_agents = FakeAgents()
    monkeypatch.setattr(orchestrate, "run_command", commands)
    monkeypatch.setattr(agents, "run_agent", fake_agents)
    return World(root, origin, commands, fake_agents)


def planner_writes_task(call):
    write_tree(call["cwd"], tasks=[(1, "ready", [], 0)])
    return AgentResult(True, "wrote T1", 0.10, "success", 0)


# ---------------------------------------------------------------- AC-1

def test_ac1_bad_id_exits_2_and_records_no_command(world):
    assert world.run("REQ-7") == 2
    assert world.commands.calls == []
    assert world.agents.calls == []


def test_ac1_draft_spec_exits_2(world):
    write_tree(world.origin, status="draft")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


def test_ac1_missing_spec_exits_2(world):
    assert world.run("REQ-123") == 2
    assert world.agents.calls == []


def test_ac1_infinite_max_usd_exits_2(world):
    write_tree(world.origin, max_usd="inf")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


# ---------------------------------------------------------------- AC-2

def test_ac2_plans_in_worktree_then_commit_push_pr(world, capsys):
    world.agents.script("planner", planner_writes_task)
    world.commands.on("gh pr create", done(stdout="https://github.com/x/y/pull/9\n"))
    assert world.run("REQ-007") == 4
    planner = world.agents.of("planner")
    assert len(planner) == 1
    assert planner[0]["cwd"] == world.root.parent / "wt-REQ-007-plan"
    assert "REQ-007" in planner[0]["prompt"] and "REQ-007-thing.md" in planner[0]["prompt"]
    names = world.commands.names()
    assert any(n.startswith("git worktree add") and "req-007/plan" in n and n.endswith("origin/main")
               for n in names)
    i_commit, i_push, i_pr = (world.commands.index(p) for p in ("git commit", "git push", "gh pr create"))
    assert 0 < i_commit < i_push < i_pr
    assert world.commands.index("git add specs tasks") < i_commit
    commit = " ".join(world.commands.calls[i_commit][0])
    assert "REQ-007: plan tasks" in commit and "Co-Authored-By" in commit
    assert "https://github.com/x/y/pull/9" in capsys.readouterr().out
    assert [c["agent"] for c in world.agents.calls] == ["planner"]
    assert len(world.cost_rows()) == 1 and ",plan,planner,0," in world.cost_rows()[0]


# ---------------------------------------------------------------- AC-3

def test_ac3_open_plan_pr_prints_url_exit_4(world, capsys):
    world.commands.on("gh pr list --head req-007/plan",
                      done(stdout='[{"url": "https://github.com/x/y/pull/5"}]'))
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []
    assert "https://github.com/x/y/pull/5" in capsys.readouterr().out


# ---------------------------------------------------------------- AC-4

def test_ac4_planner_writes_no_task_no_commit(world, capsys):
    world.agents.script("planner", AgentResult(True, "I stopped, nothing to do", 0.1, "success", 0))
    assert world.run("REQ-007") == 4
    names = world.commands.names()
    assert not any(n.startswith(("git commit", "git push", "gh pr create")) for n in names)
    assert "I stopped, nothing to do" in capsys.readouterr().out


# ---------------------------------------------------------------- AC-9

@pytest.mark.parametrize("logged,exit_code,cap", [
    (0.90, 3, None), (0.86, 3, None), (0.40, 4, 0.60), (0.445, 4, 0.55)])
def test_ac9_budget_cap(world, logged, exit_code, cap):
    world.log_cost("REQ-007", logged)
    assert world.run("REQ-007") == exit_code  # planner writes no task: exit 4
    if cap is None:
        assert world.agents.calls == []
    else:
        assert world.agents.calls[0]["cap"] == pytest.approx(cap)


def test_ac9_exactly_015_left_still_runs_with_that_cap(world):
    world.log_cost("REQ-007", 0.85)
    assert world.run("REQ-007") == 4  # planner writes no task
    assert world.agents.calls[0]["cap"] == pytest.approx(0.15)


def test_ac9_no_budget_creates_no_plan_worktree_and_leaves_nothing(world):
    world.log_cost("REQ-007", 0.90)
    assert world.run("REQ-007") == 3
    assert not any(n.startswith("git worktree add") and "req-007/plan" in n
                   for n in world.commands.names())
    assert world.agents.calls == []
    assert not (world.root.parent / "wt-REQ-007-plan").exists()
    assert world.run("REQ-007") == 3  # still 3, not 4 from a leftover


def test_ac9_remaining_is_rounded_down_to_cents():
    assert orchestrate.remaining_usd(1.00, 0.40) == orchestrate.Decimal("0.60")
    assert orchestrate.remaining_usd(1.00, 0.445) == orchestrate.Decimal("0.55")
    assert orchestrate.remaining_usd(1.00, 0.86) == orchestrate.Decimal("0.14")


# ---------------------------------------------------------------- AC-14

def test_ac14_dry_run_records_nothing_and_writes_nothing(world, capsys):
    before = world.files()
    assert world.run("REQ-007", "--dry-run") == 0
    assert world.commands.calls == [] and world.agents.calls == []
    assert world.files() == before
    out = capsys.readouterr().out
    assert "dry run: GitHub and origin/main were not checked" in out
    assert "1.00" in out


def test_ac14_dry_run_draft_exits_2(world):
    write_tree(world.root, status="draft")
    assert world.run("REQ-007", "--dry-run") == 2
    assert world.commands.calls == []


# ---------------------------------------------------------------- AC-17

def test_ac17_push_failure_exits_4_without_pr_create(world, capsys):
    world.agents.script("planner", planner_writes_task)
    world.commands.on("git push", done(rc=1, stderr="remote rejected"))
    assert world.run("REQ-007") == 4
    assert world.commands.index("gh pr create") == -1
    assert "remote rejected" in capsys.readouterr().err


# ---------------------------------------------------------------- AC-18

def test_ac18_invalid_state_json_exits_2(world):
    write_tree(world.origin, tasks=[(1, "ready", [], 0)])
    world.state_file().parent.mkdir()
    world.state_file().write_text("{not json", encoding="utf-8")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


@pytest.mark.parametrize("content", ['[1, 2]', '{"x": 1}', '{"tasks": []}', '{"tasks": {"REQ-007-T1": 5}}'])
def test_ac18_state_json_with_wrong_shape_exits_2(world, content):
    write_tree(world.origin, tasks=[(1, "ready", [], 0)])
    world.state_file().parent.mkdir()
    world.state_file().write_text(content, encoding="utf-8")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


def test_ac18_bad_cost_log_exits_2(world):
    world.cost_log.parent.mkdir()
    world.cost_log.write_text("garbage,row\n", encoding="utf-8")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


# ---------------------------------------------------------------- AC-19

def test_ac19_leftover_plan_branch_exits_4(world, capsys):
    world.commands.on("git rev-parse --verify", done(rc=0, stdout="abc\n"))
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []
    assert "req-007/plan" in capsys.readouterr().out
    assert not any(n.startswith("git branch") for n in world.commands.names())


def test_ac19_leftover_plan_folder_exits_4(world):
    (world.root.parent / "wt-REQ-007-plan").mkdir()
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []


# ---------------------------------------------------------------- AC-23

def test_ac23_lock_held_exits_4_and_is_left(world):
    write_tree(world.origin, status="draft")
    lock = world.root / ".factory" / "REQ-007.lock"
    lock.parent.mkdir()
    lock.write_text("other", encoding="utf-8")
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []
    assert lock.exists()


def test_ac23_lock_removed_after_normal_run_and_after_exit_3(world):
    lock = world.root / ".factory" / "REQ-007.lock"
    world.log_cost("REQ-007", 0.95)
    assert world.run("REQ-007") == 3
    assert not lock.exists()
    assert not (world.root.parent / "wt-REQ-007-plan").exists()  # nothing left to trip the next run
    (world.cost_log).unlink()
    assert world.run("REQ-007") == 4
    assert not lock.exists()


def test_ac23_temporary_checkout_removed(world):
    world.run("REQ-007")
    add = next(a for a, _ in world.commands.calls if a[:4] == ["git", "worktree", "add", "--detach"])
    assert not Path(add[4]).exists()
    assert ["git", "worktree", "remove", "--force", add[4]] in [a for a, _ in world.commands.calls]


# ---------------------------------------------------------------- AC-24

def test_ac24_origin_approved_working_tree_draft_goes_ahead(world):
    write_tree(world.root, status="draft")
    world.run("REQ-007")
    assert len(world.agents.of("planner")) == 1


def test_ac24_origin_draft_working_tree_approved_exits_2(world):
    write_tree(world.origin, status="draft")
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


def test_ac24_tasks_only_on_origin_are_not_planned_again(world):
    write_tree(world.origin, tasks=[(1, "ready", [], 0)])  # working tree has none
    world.run("REQ-007")
    assert world.agents.of("planner") == []
    assert not any(n.startswith("git worktree add") and "-b" in n for n in world.commands.names())


def test_ac24_tasks_only_in_working_tree_are_ignored(world):
    write_tree(world.root, tasks=[(1, "ready", [], 0)])  # origin has none
    world.run("REQ-007")
    assert len(world.agents.of("planner")) == 1


# ---------------------------------------------------------------- output encoding

def test_ac2_planner_text_with_arrow_and_emoji_prints_on_cp1252(world, monkeypatch):
    import io
    import sys
    out, err = (io.TextIOWrapper(io.BytesIO(), encoding="cp1252") for _ in range(2))
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    world.agents.script("planner", AgentResult(False, "a \u2192 b \U0001F600", 0.1, "error", 1))
    assert world.run("REQ-007") == 4
    out.flush()
    assert b"a ? b ?" in out.buffer.getvalue()


# ---------------------------------------------------------------- helper (T2 builds on it)

def test_ac9_run_logged_agent_logs_cap_for_timeout(world):
    world.agents.script("planner", AgentResult(False, "", 0.0, "timeout", -1))
    world.run("REQ-007")
    row = world.cost_rows()[0].split(",")
    assert row[5] == "1.0000" and row[7] == "timeout"


# ================================================================ REQ-007-T2

def forbidden_calls(calls):
    """AC-13: calls that must never be made."""
    temp = {a[4] for a, _ in calls if a[:4] == ["git", "worktree", "add", "--detach"]}
    bad = []
    for a, _ in calls:
        line = " ".join(a)
        if (a[:3] == ["gh", "pr", "merge"] or a[:2] == ["git", "merge"]
                or (a[:2] == ["git", "push"] and ("--force" in a or "-f" in a))
                or a[:3] == ["git", "reset", "--hard"]
                or (a[:2] == ["git", "branch"] and ("-D" in a or "-d" in a))
                or (a[:3] == ["git", "worktree", "remove"] and not set(a[3:]) & temp)):
            bad.append(line)
    return bad


@pytest.fixture(autouse=True)
def ac13_no_forbidden_calls():
    ALL_CALLS.clear()
    yield
    assert forbidden_calls(ALL_CALLS) == []


def test_ac13_checker_detects_forbidden_calls():
    temp = [(["git", "worktree", "add", "--detach", "/t", "origin/main"], Path("."))]
    for args in (["gh", "pr", "merge", "1"], ["git", "merge", "x"], ["git", "push", "--force"],
                 ["git", "push", "-f"], ["git", "reset", "--hard"], ["git", "branch", "-D", "x"],
                 ["git", "branch", "-d", "x"], ["git", "worktree", "remove", "--force", "/other"]):
        assert forbidden_calls(temp + [(args, Path("."))]), args
    assert not forbidden_calls(temp + [(["git", "worktree", "remove", "--force", "/t"], Path("."))])


T1, T2 = "REQ-007-T1", "REQ-007-T2"


def pr_after_worker(world, n, url=None):
    """gh pr list for task n's branch: no PR until a worker for it has run."""
    url = url or f"https://github.com/x/y/pull/{n}"
    branch = f"req-007/req-007-t{n}"

    def answer(args, cwd):
        ran = any(c["agent"] == "worker" and f"REQ-007-T{n}" in c["prompt"] for c in world.agents.calls)
        return done(args, json.dumps([{"url": url}]) if ran else "[]")
    world.commands.on(f"gh pr list --head {branch}", answer)
    return url


def review(verdict, body="Looks fine."):
    return AgentResult(True, f"{body}\n\n{verdict}\n", 0.10, "success", 0)


def build_world(world, tasks, **kw):
    write_tree(world.origin, tasks=tasks, **kw)
    write_tree(world.root, tasks=tasks, **kw)


def state_of(world, task=T1):
    return json.loads(world.state_file().read_text(encoding="utf-8"))["tasks"][task]


def worker_prompts(world):
    return [c["prompt"] for c in world.agents.of("worker")]


# ---------------------------------------------------------------- AC-5

def test_ac5_approved_but_unmerged_dependency_blocks_next_task(world, capsys):
    build_world(world, [(1, "ready", [], 0), (2, "ready", [T1], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    assert len(world.agents.of("worker")) == 1 and T1 in worker_prompts(world)[0]
    assert state_of(world)["state"] == "awaiting_merge"
    assert T2 not in world.state_file().read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert f"{T1} awaiting_merge https://github.com/x/y/pull/1" in out
    assert f"{T2} ready" in out


def test_ac5_merged_dependency_unlocks_next_task_and_prompt_says_merged(world):
    build_world(world, [(1, "review", [], 1), (2, "ready", [T1], 0)])
    world.write_state({T1: {"attempts": 1, "state": "awaiting_merge", "pr_url": "https://github.com/x/y/pull/1",
                            "verdict": "APPROVE", "review_file": ""}})
    world.commands.on("gh pr view", done(stdout='{"state": "MERGED"}'))
    pr_after_worker(world, 2)
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    prompts = worker_prompts(world)
    assert len(prompts) == 1 and T2 in prompts[0]
    assert f"Dependency {T1}: its pull request is merged" in prompts[0]
    assert state_of(world, T2)["state"] == "awaiting_merge"


def test_ac5_open_dependency_pr_leaves_task_waiting(world):
    build_world(world, [(1, "review", [], 1), (2, "ready", [T1], 0)])
    world.write_state({T1: {"attempts": 1, "state": "awaiting_merge", "pr_url": "U", "verdict": "APPROVE",
                            "review_file": ""}})
    world.commands.on("gh pr view", done(stdout='{"state": "OPEN"}'))
    assert world.run("REQ-007") == 0
    assert world.agents.calls == []


# ---------------------------------------------------------------- AC-6

def test_ac6_three_changes_requested_then_blocked(world, capsys):
    build_world(world, [(1, "ready", [], 0)])
    url = pr_after_worker(world, 1)
    world.agents.script("reviewer", review("CHANGES REQUESTED", "fix A"),
                        review("CHANGES REQUESTED", "fix B"), review("CHANGES REQUESTED", "fix C"))
    assert world.run("REQ-007") == 4
    prompts = worker_prompts(world)
    assert len(prompts) == 3
    assert url not in prompts[0]
    assert url in prompts[1] and "fix A" in prompts[1]
    assert url in prompts[2] and "fix B" in prompts[2] and "fix A" not in prompts[2]
    files = sorted(p.name for p in (world.root / ".factory" / "REQ-007").iterdir())
    assert files == [f"{T1}-review-{n}.md" for n in (1, 2, 3)]
    assert state_of(world)["state"] == "blocked"
    assert state_of(world)["attempts"] == 3
    assert state_of(world)["review_file"].endswith(f"{T1}-review-3.md")
    assert f"{T1} blocked" in capsys.readouterr().out
    assert sum(n.startswith("gh pr comment") for n in world.commands.names()) == 3


def test_ac6_review_is_posted_as_pr_comment_from_saved_file(world):
    build_world(world, [(1, "ready", [], 0)])
    url = pr_after_worker(world, 1)
    world.agents.script("reviewer", review("APPROVE", "unique review words"))
    world.run("REQ-007")
    call = next(a for a, _ in world.commands.calls if a[:3] == ["gh", "pr", "comment"])
    assert call[3] == url and call[4] == "--body-file"
    assert Path(call[5]).name == f"{T1}-review-1.md"
    assert "unique review words" in Path(call[5]).read_text(encoding="utf-8")


# ---------------------------------------------------------------- AC-7

def run_with_review(world, text):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", AgentResult(True, text, 0.1, "success", 0))
    world.run("REQ-007")
    return state_of(world)


def test_ac7_approve_after_trailing_blank_lines(world):
    st = run_with_review(world, "fine\n  APPROVE  \n\n   \n")
    assert st["verdict"] == "APPROVE" and st["state"] == "awaiting_merge"


def test_ac7_approve_with_a_full_stop_is_needs_human(world):
    st = run_with_review(world, "fine\nApprove.")
    assert st["verdict"] == "NEEDS HUMAN" and st["state"] == "needs_human"


@pytest.mark.parametrize("text", ["fine\nAPPROVE.", "fine\nNOT APPROVE", "fine\nI APPROVE", "fine\nCHANGES REQUESTED!"])
def test_ac7_near_miss_last_lines_are_needs_human(world, text):
    st = run_with_review(world, text)
    assert st["verdict"] == "NEEDS HUMAN" and st["state"] == "needs_human"


def test_ac7_verdict_must_be_the_last_line(world):
    st = run_with_review(world, "APPROVE\nbut actually no")
    assert st["verdict"] == "NEEDS HUMAN"


# ---------------------------------------------------------------- AC-8

def test_ac8_one_cost_row_per_agent_run(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("CHANGES REQUESTED"), review("APPROVE"))
    assert world.run("REQ-007") == 0
    rows = [r.split(",") for r in world.cost_rows()]
    assert [(r[2], r[3], r[4]) for r in rows] == [
        (T1, "worker", "1"), (T1, "reviewer", "1"), (T1, "worker", "2"), (T1, "reviewer", "2")]
    assert len(world.agents.calls) == 4


# ---------------------------------------------------------------- AC-10

def test_ac10_budget_stop_in_worker_exits_3_and_keeps_state(world):
    build_world(world, [(1, "ready", [], 0)])
    world.agents.script("worker", AgentResult(False, "", 0.2, "error_max_budget_usd", 1))
    assert world.run("REQ-007") == 3
    assert state_of(world)["state"] == "building" and state_of(world)["attempts"] == 1
    assert len(world.cost_rows()) == 1
    assert world.agents.of("reviewer") == []


def test_ac10_budget_stop_in_reviewer_exits_3_and_keeps_review_state(world):
    build_world(world, [(1, "ready", [], 0)])
    url = pr_after_worker(world, 1)
    world.agents.script("reviewer", AgentResult(False, "", 0.2, "error_max_budget_usd", 1))
    assert world.run("REQ-007") == 3
    assert state_of(world)["state"] == "review" and state_of(world)["pr_url"] == url
    assert len(world.cost_rows()) == 2


def test_ac10_timeout_makes_task_needs_human_and_logs_the_cap(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)  # a PR exists, so only the failed worker explains needs_human
    world.agents.script("worker", AgentResult(False, "slow", 0.0, "timeout", -1))
    assert world.run("REQ-007") == 4
    assert state_of(world)["state"] == "needs_human"
    assert world.agents.of("reviewer") == []
    row = world.cost_rows()[0].split(",")
    assert row[5] == "1.0000" and row[7] == "timeout"


def test_ac10_invalid_output_is_logged_at_the_cap(world):
    build_world(world, [(1, "ready", [], 0)])
    world.log_cost("REQ-007", 0.40, task="other")
    pr_after_worker(world, 1)
    world.agents.script("worker", AgentResult(False, "junk", 0.0, "invalid_output", 0))
    assert world.run("REQ-007") == 4
    assert world.agents.of("reviewer") == []
    row = world.cost_rows()[1].split(",")
    assert row[5] == "0.6000" and row[7] == "invalid_output"
    assert state_of(world)["state"] == "needs_human"


def test_ac10_failed_reviewer_makes_task_needs_human(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", AgentResult(False, "crash\nAPPROVE", 0.0, "timeout", -1))
    assert world.run("REQ-007") == 4  # the text would approve; the failed run must not count
    assert state_of(world)["state"] == "needs_human" and state_of(world)["verdict"] == ""
    assert not any(n.startswith("gh pr comment") for n in world.commands.names())


# ---------------------------------------------------------------- AC-11

def test_ac11_no_pr_after_worker_is_needs_human_and_text_saved(world):
    build_world(world, [(1, "ready", [], 0)])
    world.agents.script("worker", AgentResult(True, "I gave up", 0.1, "success", 0))
    assert world.run("REQ-007") == 4
    assert world.agents.of("reviewer") == []
    assert state_of(world)["state"] == "needs_human"
    saved = world.root / ".factory" / "REQ-007" / f"{T1}-worker-1.md"
    assert saved.read_text(encoding="utf-8") == "I gave up"


# ---------------------------------------------------------------- AC-12

def test_ac12_attempts_continue_across_runs_and_are_saved_when_worker_starts(world):
    build_world(world, [(1, "in-progress", [], 0)])
    world.write_state({T1: {"attempts": 2, "state": "building", "pr_url": "", "verdict": "", "review_file": ""}})
    seen = {}

    def worker(call):
        seen.update(state_of(world))
        return AgentResult(False, "stop", 0.1, "error", 1)
    world.agents.script("worker", worker)
    world.run("REQ-007")
    assert seen["attempts"] == 3 and seen["state"] == "building"
    assert ",worker,3," in world.cost_rows()[0]
    assert "attempt 3" in worker_prompts(world)[0]


def test_ac12_missing_state_keys_get_defaults(world):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"state": "building"}})
    world.run("REQ-007")
    assert state_of(world)["attempts"] == 1


def test_ac12_attempts_over_max_blocks_without_a_worker(world):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"attempts": 3, "state": "building"}})
    assert world.run("REQ-007") == 4
    assert world.agents.calls == [] and state_of(world)["state"] == "blocked"


# ---------------------------------------------------------------- AC-20

def test_ac20_review_state_with_open_pr_runs_only_the_reviewer(world):
    build_world(world, [(1, "in-progress", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "review", "pr_url": "U", "verdict": "", "review_file": ""}})
    world.commands.on("gh pr list --head req-007/req-007-t1", done(stdout='[{"url": "https://github.com/x/y/pull/1"}]'))
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    assert world.agents.of("worker") == [] and len(world.agents.of("reviewer")) == 1
    assert ",reviewer,1," in world.cost_rows()[0]


def test_ac20_review_state_without_open_pr_is_needs_human(world):
    build_world(world, [(1, "in-progress", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "review", "pr_url": "U"}})
    assert world.run("REQ-007") == 4
    assert world.agents.calls == [] and state_of(world)["state"] == "needs_human"


def test_ac20_building_state_builds_next_attempt_and_gives_open_pr(world):
    build_world(world, [(1, "in-progress", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "building", "pr_url": "", "verdict": "", "review_file": ""}})
    world.commands.on("gh pr list --head req-007/req-007-t1", done(stdout='[{"url": "https://github.com/x/y/pull/1"}]'))
    world.agents.script("reviewer", review("APPROVE"))
    world.run("REQ-007")
    prompt = worker_prompts(world)[0]
    assert "attempt 2" in prompt and "https://github.com/x/y/pull/1" in prompt and "Rework mode" in prompt
    assert ",worker,2," in world.cost_rows()[0]


# ---------------------------------------------------------------- AC-21

def test_ac21_needs_human_task_does_not_stop_independent_task(world):
    build_world(world, [(1, "ready", [], 0), (2, "ready", [], 0)])
    pr_after_worker(world, 1)
    pr_after_worker(world, 2)
    world.agents.script("reviewer", review("NEEDS HUMAN"), review("APPROVE"))
    assert world.run("REQ-007") == 4
    assert len(world.agents.of("worker")) == 2
    assert state_of(world, T1)["state"] == "needs_human" and state_of(world, T2)["state"] == "awaiting_merge"


def test_ac21_dependent_of_blocked_task_waits(world):
    build_world(world, [(1, "blocked", [], 3), (2, "ready", [T1], 0)])
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []


# ---------------------------------------------------------------- AC-22

def test_ac22_closed_pr_becomes_needs_human(world, capsys):
    build_world(world, [(1, "review", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "awaiting_merge", "pr_url": "U1", "verdict": "APPROVE",
                            "review_file": ""}})
    world.commands.on("gh pr view", done(stdout='{"state": "CLOSED"}'))
    assert world.run("REQ-007") == 4
    assert state_of(world)["state"] == "needs_human"
    assert world.agents.calls == []
    assert f"{T1} needs_human U1" in capsys.readouterr().out


def test_ac22_merged_task_counts_as_done_and_exit_is_0(world, capsys):
    build_world(world, [(1, "review", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "awaiting_merge", "pr_url": "U1"}})
    world.commands.on("gh pr view", done(stdout='{"state": "MERGED"}'))
    assert world.run("REQ-007") == 0
    assert f"{T1} done U1" in capsys.readouterr().out


# ---------------------------------------------------------------- AC-25

def test_ac25_no_budget_leaves_state_file_unchanged(world):
    build_world(world, [(1, "in-progress", [], 2)])
    entry = {"attempts": 2, "state": "building", "pr_url": "", "verdict": "", "review_file": ""}
    world.write_state({T1: entry})
    before = world.state_file().read_text(encoding="utf-8")
    world.log_cost("REQ-007", 0.90, task="other")
    assert world.run("REQ-007") == 3
    assert world.state_file().read_text(encoding="utf-8") == before
    assert world.agents.calls == []


def test_ac25_no_budget_for_reviewer_keeps_building_state_file(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("worker", lambda call: (world.log_cost("REQ-007", 0.90, task="other"),
                                                AgentResult(True, "ok", 0.0, "success", 0))[1])
    assert world.run("REQ-007") == 3
    assert state_of(world)["state"] == "building"
    assert world.agents.of("reviewer") == []


def test_ac25_damaged_cost_log_mid_run_exits_2(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)

    def worker(call):
        world.cost_log.parent.mkdir(exist_ok=True)
        world.cost_log.write_text("garbage,row\n", encoding="utf-8")
        return AgentResult(True, "ok", 0.0, "success", 0)
    world.agents.script("worker", worker)
    assert world.run("REQ-007") == 2
    assert world.agents.of("reviewer") == []


# ---------------------------------------------------------------- AC-26

def test_ac26_changes_requested_then_budget_stop_reworks_next_run(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("CHANGES REQUESTED", "please fix X"))
    world.agents.script("worker", AgentResult(True, "ok", 0.10, "success", 0),
                        AgentResult(False, "", 0.2, "error_max_budget_usd", 1))
    assert world.run("REQ-007") == 3
    st = state_of(world)
    assert st["state"] == "building" and st["attempts"] == 2
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    assert len(world.agents.of("worker")) == 3 and len(world.agents.of("reviewer")) == 2
    third = worker_prompts(world)[2]
    assert "Rework mode" in third and "please fix X" in third and "attempt 3" in third


def test_ac26_changes_requested_is_saved_as_building_when_the_run_stops_right_after(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", lambda call: (world.log_cost("REQ-007", 0.80, task="other"),
                                                  review("CHANGES REQUESTED"))[1])
    assert world.run("REQ-007") == 3  # the budget is gone before the next worker
    assert len(world.agents.of("worker")) == 1
    assert state_of(world)["state"] == "building" and state_of(world)["verdict"] == "CHANGES REQUESTED"


def test_ac26_changes_requested_is_saved_as_building_when_gh_pr_list_fails_next(world):
    build_world(world, [(1, "ready", [], 0)])
    url = pr_after_worker(world, 1)
    calls = []

    def listing(args, cwd):
        calls.append(1)
        if len(calls) <= 2:  # before the worker, after the worker
            return done(args, json.dumps([{"url": url}]) if len(calls) == 2 else "[]")
        return done(args, rc=1, stderr="network down")
    world.commands.on("gh pr list --head req-007/req-007-t1", listing)
    world.agents.script("reviewer", review("CHANGES REQUESTED"))
    assert world.run("REQ-007") == 4
    assert len(world.agents.of("worker")) == 1
    assert state_of(world)["state"] == "building"


def test_ac26_changes_requested_state_is_building_before_next_worker_starts(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("CHANGES REQUESTED"))
    seen = []
    world.agents.script("worker", AgentResult(True, "ok", 0.1, "success", 0),
                        lambda call: (seen.append(state_of(world)["state"]), AgentResult(False, "", 0, "error", 1))[1])
    world.run("REQ-007")
    assert seen == ["building"]


# ---------------------------------------------------------------- AC-27

def test_ac27_building_with_open_pr_and_no_review_says_so(world):
    build_world(world, [(1, "in-progress", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "building", "pr_url": "", "verdict": "", "review_file": ""}})
    world.commands.on("gh pr list --head req-007/req-007-t1", done(stdout='[{"url": "https://github.com/x/y/pull/1"}]'))
    world.run("REQ-007")
    prompt = worker_prompts(world)[0]
    assert "https://github.com/x/y/pull/1" in prompt and "No review exists yet" in prompt


def test_ac27_missing_review_file_says_no_review(world):
    build_world(world, [(1, "in-progress", [], 1)])
    world.write_state({T1: {"attempts": 1, "state": "building", "review_file": ".factory/REQ-007/gone.md"}})
    world.commands.on("gh pr list --head req-007/req-007-t1", done(stdout='[{"url": "U"}]'))
    world.run("REQ-007")
    assert "No review exists yet" in worker_prompts(world)[0]


def test_ac7_ac27_worker_prompt_names_origin_main_and_the_spec(world):
    build_world(world, [(1, "ready", [], 0)])
    world.run("REQ-007")
    prompt = worker_prompts(world)[0]
    assert "origin/main" in prompt and "git show origin/main:" in prompt
    assert "specs/REQ-007-thing.md" in prompt and f"tasks/{T1}.md" in prompt


def test_ac7_reviewer_prompt_has_pr_task_and_spec(world):
    build_world(world, [(1, "ready", [], 0)])
    url = pr_after_worker(world, 1)
    world.run("REQ-007")
    prompt = world.agents.of("reviewer")[0]["prompt"]
    assert url in prompt and f"tasks/{T1}.md" in prompt and "specs/REQ-007-thing.md" in prompt


def test_ac27_without_open_pr_prompt_is_not_rework(world):
    build_world(world, [(1, "ready", [], 0)])
    world.run("REQ-007")
    assert "Rework mode" not in worker_prompts(world)[0]
    assert "req-007/req-007-t1" in worker_prompts(world)[0]


# ---------------------------------------------------------------- AC-28

def test_ac28_state_building_beats_blocked_task_file(world):
    build_world(world, [(1, "blocked", [], 3)])
    world.write_state({T1: {"attempts": 1, "state": "building"}})
    world.run("REQ-007")
    assert ",worker,2," in world.cost_rows()[0]


def test_ac28_blocked_task_file_without_state_entry_exits_4(world, capsys):
    build_world(world, [(1, "blocked", [], 3)])
    assert world.run("REQ-007") == 4
    assert world.agents.calls == []
    assert f"{T1} blocked" in capsys.readouterr().out


# ---------------------------------------------------------------- dry run with tasks

def test_ac14_dry_run_with_tasks_prints_next_build_step(world, capsys):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"attempts": 2, "state": "building"}})
    before = world.files()
    assert world.run("REQ-007", "--dry-run") == 0
    assert world.commands.calls == [] and world.agents.calls == [] and world.files() == before
    out = capsys.readouterr().out
    assert f"run the worker on {T1} as attempt 3" in out
    assert "dry run: GitHub and origin/main were not checked" in out


def test_ac18_dry_run_non_integer_attempts_exits_2(world, capsys):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"attempts": "two", "state": "building"}})
    assert world.run("REQ-007", "--dry-run") == 2
    assert world.commands.calls == [] and world.agents.calls == []
    assert "attempts" in capsys.readouterr().err


def test_ac18_real_run_non_integer_attempts_exits_2(world):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"attempts": "two", "state": "building"}})
    assert world.run("REQ-007") == 2
    assert world.agents.calls == []


@pytest.mark.parametrize("flags", [(), ("--dry-run",)])
def test_ac18_unknown_state_exits_2_and_starts_no_agent(world, flags, capsys):
    build_world(world, [(1, "ready", [], 0)])
    world.write_state({T1: {"attempts": 0, "state": "awaiting-merge"}})
    assert world.run("REQ-007", *flags) == 2
    assert world.agents.calls == []
    assert not any(n.startswith("gh ") for n in world.commands.names())
    assert "awaiting-merge" in capsys.readouterr().err


# ---------------------------------------------------------------- AC-29

def saved_review(world, verdict="CHANGES REQUESTED", text="saved words", attempt=1, state="review"):
    name = f".factory/REQ-007/{T1}-review-{attempt}.md"
    (world.root / name).parent.mkdir(parents=True, exist_ok=True)
    (world.root / name).write_text(f"{text}\n\n{verdict}\n", encoding="utf-8")
    world.write_state({T1: {"attempts": attempt, "state": state, "pr_url": "U", "verdict": verdict,
                            "review_file": name}})
    world.commands.on("gh pr list --head req-007/req-007-t1",
                      done(stdout='[{"url": "https://github.com/x/y/pull/1"}]'))
    return name


def comments(world):
    return [a for a, _ in world.commands.calls if a[:3] == ["gh", "pr", "comment"]]


def test_ac29_saved_changes_requested_is_posted_without_a_reviewer_then_next_attempt(world):
    build_world(world, [(1, "in-progress", [], 1)])
    name = saved_review(world)
    world.agents.script("reviewer", review("APPROVE"))
    seen = {}

    def worker(call):
        seen["comments_before_worker"] = len(comments(world))
        return AgentResult(True, "done", 0.10, "success", 0)
    world.agents.script("worker", worker)
    assert world.run("REQ-007") == 0
    assert seen["comments_before_worker"] == 1  # the saved review was posted before the worker started
    posted = comments(world)
    assert len(posted) == 2  # the saved review, then the review of attempt 2
    assert posted[0][3] == "https://github.com/x/y/pull/1"
    assert Path(posted[0][5]) == world.root / name
    assert "saved words" in Path(posted[0][5]).read_text(encoding="utf-8")
    assert len(world.agents.of("worker")) == 1 and "attempt 2" in worker_prompts(world)[0]
    assert "saved words" in worker_prompts(world)[0]
    assert len(world.agents.of("reviewer")) == 1  # only the review of attempt 2
    assert state_of(world)["state"] == "awaiting_merge"


def test_ac29_saved_changes_requested_with_no_budget_for_a_worker_leaves_building(world):
    build_world(world, [(1, "in-progress", [], 1)])
    saved_review(world)
    world.log_cost("REQ-007", 0.90, task="other")
    assert world.run("REQ-007") == 3
    assert world.agents.calls == [] and len(comments(world)) == 1
    assert state_of(world)["state"] == "building"


def test_ac29_empty_verdict_runs_the_reviewer(world):
    build_world(world, [(1, "in-progress", [], 1)])
    saved_review(world, verdict="")
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    assert len(world.agents.of("reviewer")) == 1 and world.agents.of("worker") == []


def test_ac29_verdict_set_but_review_file_missing_runs_the_reviewer(world):
    build_world(world, [(1, "in-progress", [], 1)])
    name = saved_review(world)
    (world.root / name).unlink()
    seen = {}

    def reviewer(call):
        seen["comments_before"] = len(comments(world))
        seen["attempts_before"] = state_of(world)["attempts"]
        return review("APPROVE")
    world.agents.script("reviewer", reviewer)
    assert world.run("REQ-007") == 0
    assert seen == {"comments_before": 0, "attempts_before": 1}  # nothing posted, no new attempt
    assert len(world.agents.of("reviewer")) == 1 and world.agents.of("worker") == []
    assert len(comments(world)) == 1  # only the new review
    assert state_of(world)["attempts"] == 1


@pytest.mark.parametrize("verdict,expected", [("APPROVE", "awaiting_merge"), ("NEEDS HUMAN", "needs_human")])
def test_ac29_saved_approve_and_needs_human_are_posted_and_acted_on(world, verdict, expected):
    build_world(world, [(1, "in-progress", [], 1)])
    saved_review(world, verdict=verdict)
    world.run("REQ-007")
    assert world.agents.calls == [] and len(comments(world)) == 1
    assert state_of(world)["state"] == expected


def test_ac29_failed_post_keeps_review_state_and_next_run_reuses_the_saved_review(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("APPROVE", "first words"))
    world.commands.on("gh pr comment", done(rc=1, stderr="rate limit"))
    assert world.run("REQ-007") == 4
    st = state_of(world)
    assert st["state"] == "review" and st["verdict"] == "APPROVE"
    assert "first words" in (world.root / st["review_file"]).read_text(encoding="utf-8")
    world.commands.on("gh pr comment", done())
    assert world.run("REQ-007") == 0
    assert len(world.agents.of("reviewer")) == 1 and len(world.agents.of("worker")) == 1
    assert state_of(world)["state"] == "awaiting_merge"
    world.commands.on("gh pr view", done(stdout='{"state": "OPEN"}'))
    assert world.run("REQ-007") == 0
    assert len(comments(world)) == 2  # one failed, one posted; none after the move on


def test_ac29_an_old_verdict_is_not_reused_for_a_new_attempt(world):
    build_world(world, [(1, "ready", [], 0)])
    pr_after_worker(world, 1)
    world.agents.script("reviewer", review("CHANGES REQUESTED", "old words"),
                        AgentResult(False, "", 0.2, "error_max_budget_usd", 1))
    assert world.run("REQ-007") == 3  # the second reviewer stops on its budget
    assert state_of(world)["state"] == "review" and state_of(world)["verdict"] == ""
    world.agents.script("reviewer", review("APPROVE"))
    assert world.run("REQ-007") == 0
    assert len(comments(world)) == 2 and len(world.agents.of("reviewer")) == 3


@pytest.mark.parametrize("file_exists,expected", [
    (True, "post the saved review of REQ-007-T1"),
    (False, "run the reviewer on REQ-007-T1"),
])
def test_ac14_ac29_dry_run_saved_review_matches_the_real_run(world, capsys, file_exists, expected):
    build_world(world, [(1, "in-progress", [], 1)])
    name = saved_review(world)
    if not file_exists:
        (world.root / name).unlink()
    before = world.files()
    assert world.run("REQ-007", "--dry-run") == 0
    assert expected in capsys.readouterr().out
    assert world.commands.calls == [] and world.agents.calls == [] and world.files() == before


REPO_ROOT = Path(__file__).resolve().parent.parent


def _flat(rel: str) -> str:
    return " ".join((REPO_ROOT / rel).read_text(encoding="utf-8").split())


def test_ac15_gitignore_has_factory_folder():
    lines = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".factory/" in [line.strip() for line in lines]


def test_ac16_worker_and_claude_md_text():
    worker = _flat(".claude/agents/worker.md")
    for needle in ("rework mode", "the branch named in the prompt",
                   "the attempt number given in the prompt", "git show origin/main:"):
        assert needle in worker
    assert "increment" not in worker
    assert "budget.max_attempts" not in worker
    assert ("except to rework your own open PR when the prompt gives you its review"
            in _flat("CLAUDE.md"))
