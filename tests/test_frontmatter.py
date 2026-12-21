from pathlib import Path

import pytest

from factory.frontmatter import Spec, TaskFile, parse_frontmatter, read_spec, read_task_files

TASK_EXAMPLE = """---
id: REQ-001-T1
spec: REQ-001
covers: [AC-1, AC-3, AC-4]     # which acceptance criteria this task delivers
owns:                          # a subset of the spec's owns
  - factory/queue.py
  - tests/test_queue_claim.py
depends_on: []                 # other task ids
status: ready                  # ready | in-progress | review | done | blocked
attempts: 0
branch:                        # set by the worker
---

## Notes
Handoff for the next agent.
"""

TEMPLATE_FM = """---
id: REQ-000
title: One line, what the system does
status: draft             # draft → approved → in-progress → review → done | blocked
approved_by:              # a human's name, set only by that human
priority: medium          # high | medium | low
depends_on: []            # other REQ ids that must be done first
owns:                     # the only files a worker may change for this spec
  - path/to/file.py
  - tests/test_file.py
budget:
  max_usd: 3.00
  max_attempts: 3
risk: low                 # low = agent review is enough; high = human review required
verify: pytest tests/test_file.py -q
---

## Why
text
"""


def spec_text(**over):
    fields = {
        "id": "REQ-009",
        "title": "T",
        "status": "approved",
        "approved_by": "Sam",
        "priority": "high",
        "depends_on": "[]",
        "owns": "[a.py]",
        "budget": "\n  max_usd: 3.00\n  max_attempts: 3",
        "risk": "low",
        "verify": "pytest -q",
    }
    fields.update(over)
    lines = []
    for k, v in fields.items():
        if v is None:
            continue
        lines.append(f"{k}:{'' if v.startswith(chr(10)) else ' '}{v}".rstrip())
    return "---\n" + "\n".join(lines) + "\n---\n\n## Why\n"


def write_spec(tmp_path, name="REQ-009.md", **over):
    p = tmp_path / name
    p.write_text(spec_text(**over), encoding="utf-8")
    return p


def task_text(tid, spec="REQ-009", **over):
    f = {"id": tid, "spec": spec, "covers": "[AC-1]", "owns": "[a.py]",
         "depends_on": "[]", "status": "ready", "attempts": "0", "branch": ""}
    f.update(over)
    return "---\n" + "\n".join(f"{k}: {v}".rstrip() for k, v in f.items()) + "\n---\n"


def test_ac1_task_example_parses():
    d = parse_frontmatter(TASK_EXAMPLE)
    assert d["covers"] == ["AC-1", "AC-3", "AC-4"]
    assert d["owns"] == ["factory/queue.py", "tests/test_queue_claim.py"]
    assert d["depends_on"] == []
    assert d["status"] == "ready"
    assert d["attempts"] == "0"
    assert d["branch"] == ""


def test_ac2_budget_block_is_dict_of_strings():
    d = parse_frontmatter("---\nbudget:\n  max_usd: 3.00\n  max_attempts: 3\n---\n")
    assert d["budget"] == {"max_usd": "3.00", "max_attempts": "3"}


def test_ac3_crlf_same_as_lf():
    assert parse_frontmatter(TASK_EXAMPLE.replace("\n", "\r\n")) == parse_frontmatter(TASK_EXAMPLE)


def test_ac4_missing_opening_closing_and_bad_line():
    with pytest.raises(ValueError):
        parse_frontmatter("id: x\n---\n")
    with pytest.raises(ValueError):
        parse_frontmatter("---\nid: x\n")
    with pytest.raises(ValueError) as e:
        parse_frontmatter("---\nid: x\n   oops\n---\n")
    assert "3" in str(e.value)


def test_ac5_template_frontmatter(tmp_path):
    p = tmp_path / "REQ-000.md"
    p.write_text(TEMPLATE_FM, encoding="utf-8")
    s = read_spec(p)
    assert isinstance(s, Spec)
    assert s.max_usd == 3.0 and isinstance(s.max_usd, float)
    assert s.max_attempts == 3 and isinstance(s.max_attempts, int)
    assert s.approved_by == ""
    assert s.depends_on == []
    assert s.owns == ["path/to/file.py", "tests/test_file.py"]


def test_ac6_missing_field_and_bad_number(tmp_path):
    p = write_spec(tmp_path, verify=None)
    with pytest.raises(ValueError) as e:
        read_spec(p)
    assert p.name in str(e.value) and "verify" in str(e.value)
    p = write_spec(tmp_path, name="REQ-010.md",
                   budget="\n  max_usd: 3.00\n  max_attempts: three")
    with pytest.raises(ValueError) as e:
        read_spec(p)
    assert p.name in str(e.value) and "max_attempts" in str(e.value)


def test_ac7_task_order_numeric(tmp_path):
    for n in ["T10", "T2", "T1", "T01"]:
        (tmp_path / f"REQ-009-{n}.md").write_text(task_text(f"REQ-009-{n}"), encoding="utf-8")
    (tmp_path / "README.md").write_text("# hi", encoding="utf-8")
    ts = read_task_files(tmp_path, "REQ-009")
    assert [t.id for t in ts] == ["REQ-009-T1", "REQ-009-T2", "REQ-009-T10"]
    assert all(isinstance(t, TaskFile) for t in ts)
    assert ts[0].attempts == 0 and ts[0].branch == "" and ts[0].covers == ["AC-1"]


@pytest.mark.parametrize("over,field", [
    ({"attempts": "x"}, "attempts"),
    ({"status": "waiting"}, "status"),
    ({"id": "REQ-009-T7"}, "id"),
    ({"spec": "REQ-008"}, "spec"),
])
def test_ac8_bad_task_files(tmp_path, over, field):
    p = tmp_path / "REQ-009-T1.md"
    p.write_text(task_text("REQ-009-T1", **over), encoding="utf-8")
    with pytest.raises(ValueError) as e:
        read_task_files(tmp_path, "REQ-009")
    assert "REQ-009-T1.md" in str(e.value)


def test_ac9_no_files_or_no_dir(tmp_path):
    (tmp_path / "notes.md").write_text("x", encoding="utf-8")
    assert read_task_files(tmp_path, "REQ-009") == []
    assert read_task_files(tmp_path / "missing", "REQ-009") == []


def test_ac10_bom_and_arrow_in_comment(tmp_path):
    p = tmp_path / "REQ-009.md"
    p.write_text(spec_text().replace("risk: low", "risk: low  # a → b"), encoding="utf-8-sig")
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
    assert read_spec(p).risk == "low"


def test_ac11_duplicate_key_line_number():
    with pytest.raises(ValueError) as e:
        parse_frontmatter("---\nid: x\nstatus: a\nrisk: low\nstatus: b\n---\n")
    assert "5" in str(e.value)


def test_ac12_list_and_dict_shapes(tmp_path):
    p = write_spec(tmp_path, depends_on="REQ-001")
    with pytest.raises(ValueError) as e:
        read_spec(p)
    assert p.name in str(e.value) and "depends_on" in str(e.value)
    p = write_spec(tmp_path, name="REQ-010.md", budget="3")
    with pytest.raises(ValueError) as e:
        read_spec(p)
    assert p.name in str(e.value) and "budget" in str(e.value)
    p = write_spec(tmp_path, name="REQ-011.md", depends_on="")
    assert read_spec(p).depends_on == []


def test_ac13_extra_key_ignored(tmp_path):
    p = write_spec(tmp_path, owner="Sam")
    assert read_spec(p).id == "REQ-009"


def test_ac14_missing_spec_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_spec(tmp_path / "nope.md")


def test_ac15_comment_lines_ignored():
    with_c = "---\n# note\nid: x\nowns:\n  - a\n  # note\n  - b\nrisk: low\n---\n"
    without = "---\nid: x\nowns:\n  - a\n  - b\nrisk: low\n---\n"
    assert parse_frontmatter(with_c) == parse_frontmatter(without)
    assert parse_frontmatter(with_c)["owns"] == ["a", "b"]


def test_ac16_first_colon_split():
    d = parse_frontmatter('---\nverify: pytest x.py -q -k "a: b"\ntitle:Fast path\n---\n')
    assert d["verify"] == 'pytest x.py -q -k "a: b"'
    assert d["title"] == "Fast path"
    with pytest.raises(ValueError) as e:
        parse_frontmatter("---\nid: x\nmy key: x\n---\n")
    assert "3" in str(e.value)
