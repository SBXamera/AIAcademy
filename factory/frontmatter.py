"""Reader for the small YAML subset used in spec and task frontmatter."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_STATUSES = {"ready", "in-progress", "review", "done", "blocked"}


def _strip_comment(s: str) -> str:
    """Remove a trailing ' #' comment that is outside [...]."""
    depth = 0
    for i, ch in enumerate(s):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        elif ch == "#" and depth == 0 and i > 0 and s[i - 1] == " ":
            return s[: i - 1]
    return s


def _split_key(s: str, n: int) -> tuple[str, str]:
    if ":" not in s:
        raise ValueError(f"line {n}: expected 'key: value', got {s!r}")
    key, value = s.split(":", 1)
    if not _KEY.fullmatch(key):
        raise ValueError(f"line {n}: invalid key {key!r}")
    return key, value.strip()


def _inline_list(value: str, n: int) -> list[str]:
    if not value.endswith("]"):
        raise ValueError(f"line {n}: unterminated list {value!r}")
    inner = value[1:-1].strip()
    if not inner:
        return []
    items = [x.strip() for x in inner.split(",")]
    if any(x == "" for x in items):
        raise ValueError(f"line {n}: empty list item in {value!r}")
    return items


def parse_frontmatter(text: str) -> dict:
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]
    if not lines or lines[0] != "---":
        raise ValueError("line 1: frontmatter must start with '---'")
    end = None
    for i in range(1, len(lines)):
        if lines[i] == "---":
            end = i
            break
    if end is None:
        raise ValueError("frontmatter has no closing '---'")

    result: dict = {}
    current: str | None = None  # key whose block is being collected
    block: list | dict | None = None
    for i in range(1, end):
        n = i + 1
        raw = lines[i]
        if raw.lstrip().startswith("#"):
            continue
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        if line[0] != " ":
            key, value = _split_key(line, n)
            if key in result:
                raise ValueError(f"line {n}: duplicate key {key!r}")
            if value.startswith("["):
                result[key] = _inline_list(value, n)
                current = None
            elif value == "":
                result[key] = ""
                current, block = key, None
            else:
                result[key] = value
                current = None
            continue
        # indented line
        if current is None:
            raise ValueError(f"line {n}: indented line without a key before it")
        if not line.startswith("  ") or line[2] == " ":
            raise ValueError(f"line {n}: indent must be exactly 2 spaces")
        body = line[2:]
        if body.startswith("- "):
            if isinstance(block, dict):
                raise ValueError(f"line {n}: mixes list items and name: value lines")
            if block is None:
                block = []
                result[current] = block
            block.append(body[2:].strip())
        else:
            if isinstance(block, list):
                raise ValueError(f"line {n}: mixes list items and name: value lines")
            name, value = _split_key(body, n)
            if block is None:
                block = {}
                result[current] = block
            if name in block:
                raise ValueError(f"line {n}: duplicate key {name!r}")
            block[name] = value
    return result


@dataclass
class Spec:
    id: str
    title: str
    status: str
    approved_by: str
    priority: str
    depends_on: list[str]
    owns: list[str]
    max_usd: float
    max_attempts: int
    risk: str
    verify: str


@dataclass
class TaskFile:
    id: str
    spec: str
    covers: list[str]
    owns: list[str]
    depends_on: list[str]
    status: str
    attempts: int
    branch: str


def _load(path: Path) -> dict:
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        return parse_frontmatter(text)
    except ValueError as e:
        raise ValueError(f"{Path(path).name}: {e}") from None


def _err(path: Path, field: str, msg: str) -> ValueError:
    return ValueError(f"{Path(path).name}: field {field!r}: {msg}")


def _str(d: dict, path: Path, field: str) -> str:
    if field not in d:
        raise _err(path, field, "missing")
    v = d[field]
    if not isinstance(v, str):
        raise _err(path, field, "must be a string")
    return v


def _list(d: dict, path: Path, field: str) -> list[str]:
    if field not in d:
        raise _err(path, field, "missing")
    v = d[field]
    if v == "":
        return []
    if not isinstance(v, list):
        raise _err(path, field, "must be a list")
    return v


def _int(path: Path, field: str, v: str) -> int:
    try:
        return int(v)
    except ValueError:
        raise _err(path, field, f"not an integer: {v!r}") from None


def read_spec(path: Path) -> Spec:
    path = Path(path)
    d = _load(path)
    budget = d.get("budget")
    if "budget" not in d:
        raise _err(path, "budget", "missing")
    if not isinstance(budget, dict):
        raise _err(path, "budget", "must be a block of name: value lines")
    for f in ("max_usd", "max_attempts"):
        if f not in budget:
            raise _err(path, f"budget.{f}", "missing")
    try:
        max_usd = float(budget["max_usd"])
    except ValueError:
        raise _err(path, "budget.max_usd", f"not a number: {budget['max_usd']!r}") from None
    max_attempts = _int(path, "budget.max_attempts", budget["max_attempts"])
    return Spec(
        id=_str(d, path, "id"),
        title=_str(d, path, "title"),
        status=_str(d, path, "status"),
        approved_by=_str(d, path, "approved_by"),
        priority=_str(d, path, "priority"),
        depends_on=_list(d, path, "depends_on"),
        owns=_list(d, path, "owns"),
        max_usd=max_usd,
        max_attempts=max_attempts,
        risk=_str(d, path, "risk"),
        verify=_str(d, path, "verify"),
    )


def read_task_files(tasks_dir: Path, spec_id: str) -> list[TaskFile]:
    tasks_dir = Path(tasks_dir)
    if not tasks_dir.is_dir():
        return []
    pattern = re.compile(re.escape(spec_id) + r"-T([1-9][0-9]*)\.md")
    found = []
    for p in tasks_dir.iterdir():
        m = pattern.fullmatch(p.name)
        if m and p.is_file():
            found.append((int(m.group(1)), p))
    found.sort(key=lambda x: x[0])
    tasks = []
    for _, p in found:
        d = _load(p)
        task = TaskFile(
            id=_str(d, p, "id"),
            spec=_str(d, p, "spec"),
            covers=_list(d, p, "covers"),
            owns=_list(d, p, "owns"),
            depends_on=_list(d, p, "depends_on"),
            status=_str(d, p, "status"),
            attempts=_int(p, "attempts", _str(d, p, "attempts")),
            branch=_str(d, p, "branch"),
        )
        if task.status not in _STATUSES:
            raise _err(p, "status", f"must be one of {sorted(_STATUSES)}, got {task.status!r}")
        if task.id != p.stem:
            raise _err(p, "id", f"must equal file name {p.stem!r}, got {task.id!r}")
        if task.spec != spec_id:
            raise _err(p, "spec", f"must equal {spec_id!r}, got {task.spec!r}")
        tasks.append(task)
    return tasks
