---
id: REQ-004
title: Spec and task files can be read into Python objects
status: in-progress
approved_by: Sam
priority: high
depends_on: []
owns:
  - factory/frontmatter.py
  - tests/test_frontmatter.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: low
verify: pytest tests/test_frontmatter.py -q
---

## Why
The orchestrator (REQ-007) has to know a spec's status, budget and verify
command, and each task's status, dependencies and attempts. Those live in the
frontmatter of `specs/REQ-*.md` and `tasks/REQ-*-T*.md`. Python's standard
library has no YAML reader, so the exact subset the factory writes must be
defined and read the same way everywhere. This is the first of four specs
split from the original orchestrator draft.

## Scope
- A frontmatter reader for the subset of YAML the factory's files use.
- Reading one spec file into a `Spec` object.
- Reading all task files of one spec into `TaskFile` objects, in task order.

## Out of scope
- Writing or changing spec or task files.
- Full YAML (anchors, multi-line strings, quoting rules, more than one level of nesting).
- Changing `tools/spec_lint.py`, which keeps its own reader.
- Checking a spec's content rules (vague words, sections): `tools/spec_lint.py` does that.

## Interface

    # factory/frontmatter.py
    def parse_frontmatter(text: str) -> dict

    @dataclass
    class Spec:
        id: str
        title: str
        status: str
        approved_by: str       # "" when empty
        priority: str
        depends_on: list[str]
        owns: list[str]
        max_usd: float         # from budget.max_usd
        max_attempts: int      # from budget.max_attempts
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
        branch: str            # "" when empty

    def read_spec(path: Path) -> Spec
    def read_task_files(tasks_dir: Path, spec_id: str) -> list[TaskFile]

Frontmatter subset accepted by `parse_frontmatter`:
- The text starts with a line `---`, and the frontmatter ends at the next line
  `---`. Lines are split on `\n`; a trailing `\r` on a line is removed.
- A line whose first non-space character is `#` is a comment and is ignored,
  at column 0 and indented alike.
- Elsewhere, a comment starts at ` #` (space, hash) outside `[...]` and runs
  to the end of the line; it is removed. Blank lines are ignored.
- A line at column 0 is split at its first `:`. The part before it is the key
  and must match `[A-Za-z_][A-Za-z0-9_]*`, else `ValueError`. The part after
  it, with surrounding spaces removed, is the value, so values may contain
  `:`, and `key:value` without a space is accepted. This matches how
  `tools/spec_lint.py` reads frontmatter.
- `key: value` gives a string. `key:` with nothing after it gives `""`,
  unless indented lines follow.
- `key: [a, b]` gives `["a", "b"]`; `key: []` gives `[]`. Items are split on
  `,` and stripped.
- `key:` followed by lines indented with 2 spaces and starting with `- ` gives
  a list of the stripped items.
- `key:` followed by lines indented with 2 spaces of the form `name: value`
  gives a dict of strings (one level only).
- All leaf values are strings; `parse_frontmatter` converts nothing else.
- A key that appears twice at column 0 raises `ValueError`.
- An indented line with no `key:` before it, or a key whose indented lines mix
  `- ` items and `name: value` lines, raises `ValueError`.
- Anything else raises `ValueError`. A missing opening or closing `---` raises
  `ValueError` too.
- Line numbers in error messages count the opening `---` as line 1 of `text`.

Reading files:
- `read_spec` and `read_task_files` read files as UTF-8; a leading byte order
  mark (BOM) is ignored (encoding `utf-8-sig`).
- Keys not listed in `Spec` or `TaskFile` are ignored.
- List fields (`depends_on`, `owns`, `covers`) accept a list or `""`, which
  gives `[]`. String fields must be strings, and `budget` must be a dict.
  Any other shape raises `ValueError` naming the file and the field.

`read_spec`:
- A path that doesn't exist raises `FileNotFoundError`.
- Requires every `Spec` field. `max_usd` must parse as a float and
  `max_attempts` as an int. A missing field or a bad number raises
  `ValueError` naming the file and the field.

`read_task_files`:
- A `tasks_dir` that doesn't exist gives `[]`.
- Reads the files in `tasks_dir` named `<spec_id>-T<N>.md`, where `N` is a
  positive integer without leading zeros, sorted by `N` as a number. Other
  files are ignored. No matching file gives `[]`.
- Requires every `TaskFile` field; `attempts` must parse as an int, and
  `status` must be one of `ready`, `in-progress`, `review`, `done`, `blocked`.
  Otherwise it raises `ValueError` naming the file and the field.
- A file's `id` must equal its file name without `.md`, and its `spec` must
  equal `spec_id`; otherwise `ValueError` naming the file.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`. Tests use files they
write themselves under `tmp_path`, not the repo's own specs and tasks.

- AC-1: The task example in `tasks/README.md` (copied into the test, with its
  `# comments`) parses to `covers == ["AC-1", "AC-3", "AC-4"]`,
  `owns == ["factory/queue.py", "tests/test_queue_claim.py"]`,
  `depends_on == []`, `status == "ready"`, `attempts == "0"`, `branch == ""`.
- AC-2: A `budget:` block with `max_usd: 3.00` and `max_attempts: 3` parses to
  `{"max_usd": "3.00", "max_attempts": "3"}`.
- AC-3: The same text with `\r\n` line endings parses to the same result as with `\n`.
- AC-4: Text without an opening `---`, text without a closing `---`, and a
  line `   oops` (3 spaces) inside the frontmatter each raise `ValueError`;
  for the bad line, the message contains its line number.
- AC-5: `read_spec` on a copy of the frontmatter of `specs/_TEMPLATE.md` with
  `id: REQ-000` returns a `Spec` with `max_usd == 3.0`, `max_attempts == 3`,
  `approved_by == ""` and `depends_on == []`.
- AC-6: `read_spec` on a spec without `verify`, and on one with
  `max_attempts: three`, raises `ValueError` whose message names the file and
  the field.
- AC-7: Given `REQ-009-T10.md`, `REQ-009-T2.md`, `REQ-009-T1.md`,
  `REQ-009-T01.md` and `README.md`, `read_task_files(dir, "REQ-009")` returns
  the tasks with ids `REQ-009-T1`, `REQ-009-T2`, `REQ-009-T10` in that order.
- AC-8: A task file with `attempts: x`, one with `status: waiting`, one whose
  `id` differs from its file name, and one whose `spec` is another spec each
  raise `ValueError` naming the file.
- AC-9: `read_task_files` on a directory without matching files, and on a
  directory that doesn't exist, returns `[]`.
- AC-10: A spec file saved as UTF-8 with a BOM and containing `→` in a
  comment is read by `read_spec` without error, also on Windows.
- AC-11: A frontmatter with `status:` on line 3 and again on line 5 (counting
  the opening `---` as line 1) raises `ValueError` whose message contains `5`.
- AC-12: `read_spec` on a spec with `depends_on: REQ-001`, and on one with
  `budget: 3`, raises `ValueError` naming the file and the field; one with
  `depends_on:` and nothing after it gives `depends_on == []`.
- AC-13: A spec with an extra key `owner: Sam` is read without error.
- AC-14: `read_spec` on a path that doesn't exist raises `FileNotFoundError`.
- AC-15: A frontmatter with `# note` at column 0 and `  # note` between two
  `  - ` list items parses as if both lines were absent.
- AC-16: `verify: pytest x.py -q -k "a: b"` gives
  `"pytest x.py -q -k \"a: b\""` (the text after the first `:`, stripped);
  `title:Fast path` gives `"Fast path"`; a line `my key: x` raises
  `ValueError` containing its line number.

## Constraints
- Python 3.11. Code in `factory/` uses the standard library only. Tests use pytest.
- Must work on Linux. The verify command is also run on Windows during development.

## Decisions
- 2026-12-21: Split from the original REQ-004 orchestrator draft after its
  readiness check returned 16 questions: reader (REQ-004), agent runner and
  cost log (REQ-006), orchestrator with one worker (REQ-007), parallel
  workers (REQ-008). (Sam)
- 2026-12-21: Values stay strings in `parse_frontmatter`; only `read_spec`
  and `read_task_files` convert numbers, so errors name the field. (Sam)
- 2026-12-21: Readiness answers: files are UTF-8 with an optional BOM; line
  numbers count the opening `---` as line 1; wrong shapes and duplicate keys
  are errors; unknown keys are ignored so specs can grow; ` #` always starts a
  comment outside `[...]`; a missing spec file raises `FileNotFoundError` and
  a missing tasks directory gives `[]`. (Sam, readiness check)
- 2026-12-21: Lines starting with `#` are comments; keys split at the first
  `:` as `tools/spec_lint.py` does, so values may contain colons. (Sam,
  readiness check)

## Open questions
