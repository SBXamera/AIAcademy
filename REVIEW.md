# Review rules

Used by the reviewer agent (`.claude/agents/reviewer.md`) and by people.
The reviewer gets the spec, the task and the diff. It does not get the
worker's reasoning.

## Severity

- **High**: an acceptance criterion isn't met, or is "met" by a test that
  doesn't test it; a file outside the task's `owns` was changed; a secret or
  token was committed; data loss; something from Out of scope was built.
- **Medium**: a real bug with limited reach; missing error handling on a path
  that happens in practice; an edge case named in the spec has no test.
- **Low**: anything else worth a human look. Report at most five Low findings.
- Style and naming are not findings unless they hide a bug.

## Evidence

- Cite `path:line` for every finding. A claim about how other code behaves
  needs a citation in that code, not an inference from names.
- Mark what you could not confirm as "(uncertain)". Fewer confirmed findings
  beat many guesses.

## Always check

- For each AC in the spec: which test covers it, and does that test actually
  fail if the behavior is broken?
- The `verify` command passes on the PR branch. Run it.
- `git diff --name-only main...HEAD` lists only files in the task's `owns`,
  plus the task file itself. In the task file, only `status`, `attempts`,
  `branch` and `## Notes` may change.
- No new dependencies unless the spec's Constraints allow them.
- Commit messages carry `Implements: REQ-NNN/AC-N` trailers.

## Do not report

- What the linter or the tests already catch.
- Problems that existed before this PR. List them under "Pre-existing" at the
  end, as candidates for a new spec, not as findings.

## Verdict

End with one line: `APPROVE`, `CHANGES REQUESTED` (any High or Medium finding),
or `NEEDS HUMAN` (the spec itself looks wrong or ambiguous).
