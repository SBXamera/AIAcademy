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
    assert world.agents.calls == []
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
