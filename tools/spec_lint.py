#!/usr/bin/env python3
"""Check specs/REQ-*.md files for missing fields and wording you can't test.

Usage: python3 tools/spec_lint.py [spec.md ...]   (default: specs/REQ-*.md)
Exit code 1 if any spec has errors. Standard library only.
"""
import re
import sys
from pathlib import Path

REQUIRED_KEYS = ["id", "title", "status", "priority", "owns", "budget", "risk", "verify"]
STATUSES = {"draft", "approved", "in-progress", "review", "done", "blocked"}
REQUIRED_SECTIONS = ["Why", "Scope", "Out of scope", "Acceptance criteria", "Constraints"]
# Words that sound like requirements but can't be tested. Replace each with a
# number or a named case. Put "lint: allow" on a line to skip it.
VAGUE = [
    "fast", "quick", "quickly", "slow", "robust", "user-friendly", "intuitive",
    "appropriate", "appropriately", "properly", "reasonable", "efficient",
    "efficiently", "seamless", "seamlessly", "easy", "easily", "simple", "etc",
    "as needed", "if needed", "and so on", "should handle", "gracefully",
    "scalable", "secure", "nice", "clean", "good", "better",
]


def parse_frontmatter(text):
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return None, text
    data, last = {}, None
    for raw in text[4:end].splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith(" "):
            key, _, val = line.partition(":")
            last = key.strip()
            val = val.strip()
            data[last] = [] if val == "" else ([] if val == "[]" else val)
        elif line.strip().startswith("- ") and last:
            if not isinstance(data[last], list):
                data[last] = []
            data[last].append(line.strip()[2:].strip())
        elif ":" in line and last:
            if not isinstance(data[last], dict):
                data[last] = {}
            k, _, v = line.strip().partition(":")
            data[last][k.strip()] = v.strip()
    return data, text[end + 5:]


def strip_noise(body):
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)
    body = re.sub(r"```.*?```", "", body, flags=re.S)
    body = re.sub(r"`[^`\n]*`", "", body)
    return "\n".join(
        l for l in body.splitlines()
        if not l.startswith("    ") and "lint: allow" not in l
    )


def lint(path):
    errors = []
    text = Path(path).read_text(encoding="utf-8")
    fm, body = parse_frontmatter(text)
    if fm is None:
        return ["no frontmatter (file must start with a --- block)"]

    for key in REQUIRED_KEYS:
        if not fm.get(key):
            errors.append("frontmatter: '%s' is missing or empty" % key)
    sid = fm.get("id", "")
    if sid and not Path(path).name.startswith(sid + "-"):
        errors.append("file name must start with its id '%s-'" % sid)
    status = fm.get("status")
    if status and status not in STATUSES:
        errors.append("status '%s' is not one of %s" % (status, sorted(STATUSES)))
    if status in {"approved", "in-progress", "review", "done"} and not fm.get("approved_by"):
        errors.append("status is '%s' but approved_by is empty" % status)
    budget = fm.get("budget")
    if isinstance(budget, dict):
        for k in ("max_usd", "max_attempts"):
            if not budget.get(k):
                errors.append("budget.%s is missing" % k)
    elif budget:
        errors.append("budget must have max_usd and max_attempts")

    sections = {}
    current = None
    for line in body.splitlines():
        m = re.match(r"^## (.+?)\s*$", line)
        if m:
            current = m.group(1)
            sections[current] = []
        elif current:
            sections[current].append(line)
    for name in REQUIRED_SECTIONS:
        content = "\n".join(sections.get(name, []))
        if not strip_noise(content).strip():
            errors.append("section '## %s' is missing or empty" % name)

    acs = re.findall(r"^- AC-(\d+):", "\n".join(sections.get("Acceptance criteria", [])), re.M)
    nums = [int(n) for n in acs]
    if nums and nums != list(range(1, len(nums) + 1)):
        errors.append("ACs must be numbered AC-1, AC-2, ... without gaps: found %s" % nums)

    open_q = strip_noise("\n".join(sections.get("Open questions", []))).strip()
    if open_q and status == "approved":
        errors.append("status is 'approved' but there are open questions")

    checked = strip_noise(body)
    for n, line in enumerate(checked.splitlines(), 1):
        if line.startswith("#"):
            continue
        for word in VAGUE:
            if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(word), line, re.I):
                errors.append("vague word '%s': %s" % (word, line.strip()[:80]))
    return errors


def main(argv):
    paths = argv or sorted(str(p) for p in Path("specs").glob("REQ-*.md"))
    if not paths:
        print("no specs found")
        return 0
    failed = 0
    for p in paths:
        errs = lint(p)
        if errs:
            failed += 1
            print("FAIL %s" % p)
            for e in errs:
                print("  - %s" % e)
        else:
            print("ok   %s" % p)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
