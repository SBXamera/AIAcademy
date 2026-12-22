---
id: REQ-006
title: One agent runs headless with a spending cap, and its cost is logged per task
status: in-progress
approved_by: Sam
priority: high
depends_on: []
owns:
  - factory/agents.py
  - tests/test_agents.py
  - tests/fake_claude.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: high
verify: pytest tests/test_agents.py -q
---

## Why
The orchestrator (REQ-007) starts paid Claude agents with nobody watching. Each
run must have a spending cap, a time limit, and a defined result even when the
agent fails, and every run's cost must be logged per spec and task, so budgets
can be enforced and expensive specs can be seen. This is the second of four
specs split from the original orchestrator draft.

## Scope
- A function that runs one agent with the Claude Code CLI and returns its
  result, cost and failure reason.
- A cost log: appending one row per agent run, and summing a spec's cost.

## Out of scope
- Choosing which agent to run, or what to do with its result (REQ-007).
- Running agents in parallel (REQ-008).
- Retrying a failed run.
- Any call to the real Claude CLI in tests.

## Interface

    # factory/agents.py
    @dataclass
    class AgentResult:
        ok: bool          # exit code 0, valid JSON, is_error false, subtype "success"
        text: str         # the JSON field "result" if it is a string, else ""
        cost_usd: float   # the JSON field "total_cost_usd" if it is a number, else 0.0
        reason: str       # "success", the JSON "subtype", or "invalid_output",
                          # "not_found", "timeout"
        exit_code: int    # the process exit code; -1 for not_found and timeout

    def run_agent(agent: str, prompt: str, cwd: Path, max_budget_usd: float,
                  timeout_s: int = 1800,
                  command: list[str] | None = None) -> AgentResult

    def append_cost(log_path: Path, spec: str, task: str, agent: str,
                    attempt: int, result: AgentResult) -> None

    def spent_usd(log_path: Path, spec: str) -> float

`run_agent`:
- Runs `command + ["-p", "--agent", agent, "--output-format", "json",
  "--max-budget-usd", f"{max_budget_usd:.2f}", "--permission-mode", "auto"]`
  in `cwd`, with `prompt` written to standard input (not as an argument, so
  long prompts fit on Windows).
- `command` defaults to `[os.environ.get("FACTORY_CLAUDE", "claude")]`. Tests
  pass `[sys.executable, "tests/fake_claude.py"]` (absolute path).
- `max_budget_usd` is the cap for this one run; computing it from a spec's
  budget is the caller's job (REQ-007).
- Standard output is parsed as one JSON object. Standard error is ignored.
- `ok` is true only when all of these hold: exit code 0, `is_error` is
  `false`, and `subtype` is `"success"`.
- `reason`: if the JSON object has a string `subtype`, that `subtype`, except
  that `"success"` with `ok` false gives `"inconsistent_result"`. A JSON
  object without a string `subtype` gives `"invalid_output"`.
- `cost_usd`: `total_cost_usd` if it is an `int` or `float` and not a `bool`,
  else `0.0`.
- `exit_code` is the real exit code in every case except `not_found` and
  `timeout`.
- If the executable can't be found: `ok=False`, `reason="not_found"`,
  `cost_usd=0.0`, no exception.
- After `timeout_s` seconds the process and all its child processes are
  killed: `ok=False`, `reason="timeout"`, `cost_usd=0.0`. On Linux the process
  is started in its own session and the whole process group is killed; on
  Windows the tree is killed with `taskkill /F /T /PID <pid>`.
- If standard output isn't a JSON object: `ok=False`, `reason="invalid_output"`,
  `cost_usd=0.0`, and `exit_code` is the real exit code.
- `run_agent` never raises for these four cases.

Cost log (`append_cost`, `spent_usd`):
- A CSV file with header `timestamp,spec,task,agent,attempt,cost_usd,ok,reason`.
  The header is written when the file doesn't exist yet; its directory is
  created if missing.
- `timestamp` is UTC ISO-8601 to whole seconds, ending in `+00:00`. `task` is
  `""` for runs not tied to a task. `cost_usd` is written with 4 decimals.
  `ok` is `true` or `false`.
- A row is appended for every run, also when `ok` is false.
- Each row is formatted with Python's `csv` module (values containing commas,
  quotes or newlines are quoted) into one string, then written with one
  `write` call on a file opened in append mode, encoding UTF-8.
- If the file or its directory can't be written, `append_cost` raises the
  `OSError`; the caller decides what to do.
- `spent_usd` sums `cost_usd` over the rows whose `spec` matches; a missing
  file gives `0.0`. Line numbers count the header as line 1. Blank lines are
  skipped. A row with the wrong number of fields, a `cost_usd` that isn't a
  number, or a header line anywhere but line 1 raises `ValueError` naming the
  line number.

`tests/fake_claude.py`: a test helper that reads standard input and the
arguments, and prints a JSON result chosen through environment variables set
by the test (for example success text and cost, an error subtype, invalid
output, or a sleep for the timeout case). It also writes its arguments,
standard input, working directory and process id to a file named by an
environment variable, so tests can check them. For the timeout case it can
also start a child process and record that child's process id.
- Tests import `factory.agents` through the `pythonpath = ["."]` setting in
  `pyproject.toml` (REQ-001); no `conftest.py` is needed.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given the fake prints `{"type": "result", "subtype": "success",
  "is_error": false, "result": "done", "total_cost_usd": 0.42}` and exits 0,
  `run_agent` returns `ok=True`, `text="done"`, `cost_usd=0.42`,
  `reason="success"`, `exit_code=0`.
- AC-2: The fake receives exactly the arguments in Interface, in that order,
  with `--max-budget-usd 1.50` for `max_budget_usd=1.5`, runs in `cwd`, and
  reads the prompt from standard input. A prompt of 40 000 characters reaches
  it unchanged.
- AC-3: Given the fake prints `{"type": "result", "subtype":
  "error_max_budget_usd", "is_error": true, "total_cost_usd": 0.14,
  "errors": ["Reached maximum budget ($0.05)"]}` and exits 1, `run_agent`
  returns `ok=False`, `text=""`, `cost_usd=0.14`,
  `reason="error_max_budget_usd"`, `exit_code=1`.
- AC-4: Given `command=["no-such-program-xyz"]`, `run_agent` returns
  `ok=False`, `reason="not_found"`, `cost_usd=0.0` and doesn't raise.
- AC-5: Given the fake starts a child process and both sleep longer than
  `timeout_s=2`, `run_agent` returns within 10 s with `ok=False`,
  `reason="timeout"`, and neither the fake nor its child is still running
  (checked by their recorded process ids).
- AC-6: Given the fake prints `not json` and exits 0, `run_agent` returns
  `ok=False`, `reason="invalid_output"`, `cost_usd=0.0`.
- AC-7: After two `append_cost` calls on a missing file, the file has the
  header and two rows in the format in Interface, including a row with
  `ok=false` and its cost.
- AC-8: Given rows for `REQ-006` costing 0.40 and 0.1234 and a row for
  `REQ-007` costing 5.00, `spent_usd(path, "REQ-006")` returns 0.5234
  (within 0.00005), and `spent_usd` on a missing file returns 0.0.
- AC-9: A log whose line 3 has the wrong number of fields, and a log whose
  line 2 has `cost_usd` `abc`, each make `spent_usd` raise `ValueError` whose
  message contains that line number. A blank line is skipped without error.
- AC-10: With `FACTORY_CLAUDE` set to the fake (through a test-made wrapper
  command) and `command=None`, `run_agent` runs the program named in
  `FACTORY_CLAUDE`.
- AC-11: Exit code 0 with `is_error: true` and `subtype: "success"` gives
  `ok=False`, `reason="inconsistent_result"`, `exit_code=0`. Exit code 1 with
  a success JSON gives `ok=False`, `reason="inconsistent_result"`,
  `exit_code=1`. A JSON object without `subtype` gives
  `reason="invalid_output"`.
- AC-12: `"total_cost_usd": 2` gives `cost_usd=2.0`; `"total_cost_usd": true`
  gives `cost_usd=0.0`.
- AC-13: `append_cost` with `task="a,b"` writes a row that `csv.reader` reads
  back with `task == "a,b"`.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.
- Tests never start the real Claude CLI and never reach the network.
- Facts from a real run on 2026-12-21 (Claude Code 2.1.353, Windows):
  `--max-budget-usd 0.05` stopped after one turn that cost 0.14 USD, so the
  cap is checked after each turn and a run can overshoot it by one turn. The
  failed run's JSON had `type`, `subtype` (`error_max_budget_usd`),
  `is_error` (true), `total_cost_usd`, `errors` and no `result` field, and
  exited with code 1. The success case's `result` field wasn't observed; the
  first real run of the orchestrator confirms it. Reading the prompt from
  standard input with `-p` and no prompt argument wasn't tested in that run
  either.

## Decisions
- 2026-12-21: Agents run as `claude -p --agent <name> --output-format json
  --max-budget-usd <remaining>`, so every run has a spending cap and reports
  its cost. (Sam, carried over from the original REQ-004)
- 2026-12-21: Headless agents use `--permission-mode auto`; the deny rules in
  `.claude/settings.json` still apply. `bypassPermissions` is rejected because
  it skips every check. (Sam, carried over from the original REQ-004)
- 2026-12-21: `risk: high`, because this code starts paid agents. (Sam,
  carried over from the original REQ-004)
- 2026-12-21: The prompt goes through standard input, not as an argument,
  because review texts can exceed Windows' command-line limit. (Sam)
- 2026-12-21: A 30-minute default time limit per agent run. (Sam)
- 2026-12-21: The cost log lives in `logs/costs.csv`, which `.gitignore`
  already excludes, so it stays on the machine that ran the agents. (Sam)
- 2026-12-21: Readiness answers: `ok` needs exit code, `is_error` and
  `subtype` to agree; a timeout kills the agent's child processes too, so
  helpers can't keep running and spending; cost-log rows use the `csv`
  module, line numbers count the header as line 1, and write errors are
  raised to the caller. (Sam, readiness check)

## Open questions
