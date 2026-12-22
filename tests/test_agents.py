import csv
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from factory.agents import AgentResult, append_cost, run_agent, spent_usd

FAKE = str(Path(__file__).resolve().parent / "fake_claude.py")
FAKE_CMD = [sys.executable, FAKE]
HEADER = "timestamp,spec,task,agent,attempt,cost_usd,ok,reason"

SUCCESS = {"type": "result", "subtype": "success", "is_error": False,
           "result": "done", "total_cost_usd": 0.42}


def fake_env(monkeypatch, tmp_path, stdout="", exit_code=0, sleep=None, child=False):
    rec = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(rec))
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", stdout if isinstance(stdout, str) else json.dumps(stdout))
    monkeypatch.setenv("FAKE_CLAUDE_EXIT", str(exit_code))
    if sleep is not None:
        monkeypatch.setenv("FAKE_CLAUDE_SLEEP", str(sleep))
    if child:
        monkeypatch.setenv("FAKE_CLAUDE_CHILD", "1")
    return rec


def run(tmp_path, prompt="hi", **kw):
    return run_agent("worker", prompt, tmp_path, 1.5, command=FAKE_CMD, **kw)


def test_ac1_success(monkeypatch, tmp_path):
    fake_env(monkeypatch, tmp_path, SUCCESS)
    r = run(tmp_path)
    assert r == AgentResult(ok=True, text="done", cost_usd=0.42,
                            reason="success", exit_code=0)


def test_ac2_arguments_cwd_and_stdin(monkeypatch, tmp_path):
    rec = fake_env(monkeypatch, tmp_path, SUCCESS)
    cwd = tmp_path / "work"
    cwd.mkdir()
    prompt = "å" + "x" * 39_998 + "\n"
    assert len(prompt) == 40_000
    run_agent("worker", prompt, cwd, 1.5, command=FAKE_CMD)
    data = json.loads(rec.read_text(encoding="utf-8"))
    assert data["args"] == ["-p", "--agent", "worker", "--output-format", "json",
                            "--max-budget-usd", "1.50", "--permission-mode", "auto"]
    assert os.path.samefile(data["cwd"], cwd)
    assert data["stdin"] == prompt


def test_ac3_budget_error(monkeypatch, tmp_path):
    out = {"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
           "total_cost_usd": 0.14, "errors": ["Reached maximum budget ($0.05)"]}
    fake_env(monkeypatch, tmp_path, out, exit_code=1)
    r = run(tmp_path)
    assert r == AgentResult(False, "", 0.14, "error_max_budget_usd", 1)


def test_ac4_not_found(tmp_path):
    r = run_agent("worker", "hi", tmp_path, 1.0, command=["no-such-program-xyz"])
    assert r.ok is False
    assert r.reason == "not_found"
    assert r.cost_usd == 0.0
    assert r.exit_code == -1


def _gone(pid):
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                             capture_output=True, text=True).stdout
        return "No tasks" in out
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("State:"):
                    return line.split()[1] == "Z"
    except OSError:
        return True
    return False


def test_ac5_timeout_kills_tree(monkeypatch, tmp_path):
    if sys.platform != "win32" and not os.path.isdir("/proc"):
        pytest.skip("cannot verify process exit without /proc on this platform")
    rec = fake_env(monkeypatch, tmp_path, "", sleep=60, child=True)
    start = time.monotonic()
    r = run(tmp_path, timeout_s=2)
    assert time.monotonic() - start < 10
    assert r.ok is False
    assert r.reason == "timeout"
    assert r.cost_usd == 0.0
    assert r.exit_code == -1
    data = json.loads(rec.read_text(encoding="utf-8"))
    assert data["child_pid"]
    time.sleep(0.5)
    assert _gone(data["pid"])
    assert _gone(data["child_pid"])


def test_ac6_invalid_output(monkeypatch, tmp_path):
    fake_env(monkeypatch, tmp_path, "not json")
    r = run(tmp_path)
    assert (r.ok, r.reason, r.cost_usd, r.exit_code) == (False, "invalid_output", 0.0, 0)


def _result(**kw):
    base = dict(ok=True, text="", cost_usd=0.0, reason="success", exit_code=0)
    base.update(kw)
    return AgentResult(**base)


def test_ac7_append_cost_format(tmp_path):
    log = tmp_path / "sub" / "costs.csv"
    append_cost(log, "REQ-006", "REQ-006-T1", "worker", 1, _result(cost_usd=0.5))
    append_cost(log, "REQ-006", "", "worker", 2,
                _result(ok=False, reason="timeout", cost_usd=0.14))
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0] == HEADER
    assert len(lines) == 3
    r1 = next(csv.reader([lines[1]]))
    r2 = next(csv.reader([lines[2]]))
    assert r1[1:] == ["REQ-006", "REQ-006-T1", "worker", "1", "0.5000", "true", "success"]
    assert r2[1:] == ["REQ-006", "", "worker", "2", "0.1400", "false", "timeout"]
    assert r1[0].endswith("+00:00") and len(r1[0]) == len("2026-12-22T10:00:00+00:00")
    assert "." not in r1[0]


def _write(path, text):
    path.write_text(text, encoding="utf-8", newline="")
    return path


def test_ac8_spent_usd(tmp_path):
    log = tmp_path / "costs.csv"
    append_cost(log, "REQ-006", "T1", "w", 1, _result(cost_usd=0.40))
    append_cost(log, "REQ-006", "T1", "w", 2, _result(cost_usd=0.1234))
    append_cost(log, "REQ-007", "T1", "w", 1, _result(cost_usd=5.00))
    assert spent_usd(log, "REQ-006") == pytest.approx(0.5234, abs=0.00005)
    assert spent_usd(tmp_path / "missing.csv", "REQ-006") == 0.0


def test_ac9_malformed_log(tmp_path):
    row = "2026-12-22T10:00:00+00:00,REQ-006,T1,w,1,0.1000,true,success"
    bad_fields = _write(tmp_path / "a.csv", f"{HEADER}\n{row}\nonly,two\n")
    with pytest.raises(ValueError, match=r"line 3\b"):
        spent_usd(bad_fields, "REQ-006")
    bad_cost = _write(tmp_path / "b.csv",
                      f"{HEADER}\n2026-12-22T10:00:00+00:00,REQ-006,T1,w,1,abc,true,success\n")
    with pytest.raises(ValueError, match=r"line 2\b"):
        spent_usd(bad_cost, "REQ-006")
    dup_header = _write(tmp_path / "d.csv", f"{HEADER}\n{row}\n{HEADER}\n")
    with pytest.raises(ValueError, match=r"line 3\b"):
        spent_usd(dup_header, "REQ-006")
    blank = _write(tmp_path / "c.csv", f"{HEADER}\n\n{row}\n\n")
    assert spent_usd(blank, "REQ-006") == pytest.approx(0.1)


def test_ac10_factory_claude_env(monkeypatch, tmp_path):
    rec = fake_env(monkeypatch, tmp_path, SUCCESS)
    if sys.platform == "win32":
        wrapper = tmp_path / "wrap.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{FAKE}" %*\r\n')
    else:
        wrapper = tmp_path / "wrap.sh"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
        wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("FACTORY_CLAUDE", str(wrapper))
    # PATH is REPLACED by a decoy-only directory: if FACTORY_CLAUDE were ignored, the
    # real CLI can never be found or started (a regression shows as not_found/97).
    decoy_dir = tmp_path / "decoy"
    decoy_dir.mkdir()
    if sys.platform == "win32":
        (decoy_dir / "claude.cmd").write_text("@echo off\r\nexit /b 97\r\n")
    else:
        decoy = decoy_dir / "claude"
        decoy.write_text("#!/bin/sh\nexit 97\n")
        decoy.chmod(decoy.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", str(decoy_dir))
    r = run_agent("worker", "hello", tmp_path, 1.5)
    assert r.ok is True and r.text == "done" and r.exit_code == 0
    data = json.loads(rec.read_text(encoding="utf-8"))
    assert data["stdin"] == "hello"


def test_ac11_inconsistent_and_invalid(monkeypatch, tmp_path):
    fake_env(monkeypatch, tmp_path, dict(SUCCESS, is_error=True), exit_code=0)
    r = run(tmp_path)
    assert (r.ok, r.reason, r.exit_code) == (False, "inconsistent_result", 0)
    fake_env(monkeypatch, tmp_path, SUCCESS, exit_code=1)
    r = run(tmp_path)
    assert (r.ok, r.reason, r.exit_code) == (False, "inconsistent_result", 1)
    no_subtype = {k: v for k, v in SUCCESS.items() if k != "subtype"}
    fake_env(monkeypatch, tmp_path, no_subtype)
    r = run(tmp_path)
    assert (r.ok, r.reason) == (False, "invalid_output")
    fake_env(monkeypatch, tmp_path, "[1, 2]")
    assert run(tmp_path).reason == "invalid_output"


def test_ac12_cost_types(monkeypatch, tmp_path):
    fake_env(monkeypatch, tmp_path, dict(SUCCESS, total_cost_usd=2))
    r = run(tmp_path)
    assert r.cost_usd == 2.0 and isinstance(r.cost_usd, float)
    fake_env(monkeypatch, tmp_path, dict(SUCCESS, total_cost_usd=True))
    assert run(tmp_path).cost_usd == 0.0


def test_ac13_comma_in_task_roundtrip(tmp_path):
    log = tmp_path / "costs.csv"
    append_cost(log, "REQ-006", "a,b", "worker", 1, _result())
    with open(log, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    assert rows[1][2] == "a,b"
