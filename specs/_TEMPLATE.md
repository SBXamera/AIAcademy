---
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
Two or three sentences: the problem, and who has it. Agents use this to make
judgment calls the spec didn't foresee.

## Scope
- What will exist when this is done.

## Out of scope
- What a helpful agent might add but must not. Name the spec that covers it, if any.

## Interface
Exact signatures, file formats, endpoints, payloads. Anything another component
depends on.

## Acceptance criteria
Every AC gets at least one test named `test_ac<N>_...`.

- AC-1: Given <state>, when <action>, then <observable result>.
- AC-2: Error and edge cases get their own ACs, with the exact expected behavior.

## Constraints
- Language and version, allowed dependencies, performance limits as numbers.

## Decisions
- YYYY-MM-DD: What was decided and why. (who)

## Open questions
<!-- An agent that finds an ambiguity writes it here, sets status: blocked and
     stops. A human answers, moves the answer into Decisions, and sets status
     back to approved. -->
