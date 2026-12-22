"""Run one Claude Code agent headless, and keep a per-task cost log."""
from __future__ import annotations

import csv
import io
import json
import os
import signal
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

COST_HEADER = ["timestamp", "spec", "task", "agent", "attempt", "cost_usd", "ok", "reason"]


@dataclass
class AgentResult:
    ok: bool
    text: str
    cost_usd: float
    reason: str
    exit_code: int


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _parse(stdout: str, exit_code: int) -> AgentResult:
    try:
        data = json.loads(stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return AgentResult(False, "", 0.0, "invalid_output", exit_code)
    cost = data.get("total_cost_usd")
    cost_usd = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else 0.0
    text = data.get("result")
    text = text if isinstance(text, str) else ""
    subtype = data.get("subtype")
    if not isinstance(subtype, str):
        return AgentResult(False, text, cost_usd, "invalid_output", exit_code)
    ok = exit_code == 0 and data.get("is_error") is False and subtype == "success"
    reason = "inconsistent_result" if subtype == "success" and not ok else subtype
    return AgentResult(ok, text, cost_usd, reason, exit_code)


def run_agent(agent: str, prompt: str, cwd: Path, max_budget_usd: float,
              timeout_s: int = 1800,
              command: list[str] | None = None) -> AgentResult:
    if command is None:
        command = [os.environ.get("FACTORY_CLAUDE", "claude")]
    argv = list(command) + ["-p", "--agent", agent, "--output-format", "json",
                            "--max-budget-usd", f"{max_budget_usd:.2f}",
                            "--permission-mode", "auto"]
    kwargs = {}
    if sys.platform != "win32":
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                **kwargs)
    except FileNotFoundError:
        return AgentResult(False, "", 0.0, "not_found", -1)
    try:
        out, _ = proc.communicate(input=prompt.encode("utf-8"), timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        # Do not close the pipes here: communicate's reader threads may still hold
        # them, and closing blocks while a surviving descendant keeps the pipe open.
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        return AgentResult(False, "", 0.0, "timeout", -1)
    return _parse(out.decode("utf-8", errors="replace"), proc.returncode)


def append_cost(log_path: Path, spec: str, task: str, agent: str,
                attempt: int, result: AgentResult) -> None:
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    if not log_path.exists():
        w.writerow(COST_HEADER)
    stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    w.writerow([stamp, spec, task, agent, attempt, f"{result.cost_usd:.4f}",
                "true" if result.ok else "false", result.reason])
    with open(log_path, "a", newline="", encoding="utf-8") as f:
        f.write(buf.getvalue())


def spent_usd(log_path: Path, spec: str) -> float:
    log_path = Path(log_path)
    if not log_path.exists():
        return 0.0
    total = 0.0
    with open(log_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        for row in reader:
            line = reader.line_num
            if not row:
                continue
            if row == COST_HEADER:
                if line != 1:
                    raise ValueError(f"line {line}: header row after line 1")
                continue
            if len(row) != len(COST_HEADER):
                raise ValueError(f"line {line}: expected {len(COST_HEADER)} fields, got {len(row)}")
            try:
                cost = float(row[5])
            except ValueError:
                raise ValueError(f"line {line}: cost_usd is not a number: {row[5]!r}") from None
            if row[1] == spec:
                total += cost
    return total
