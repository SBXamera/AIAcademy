# Readiness check

Pretend you must implement this spec alone, with no way to ask anyone, and
that you'll be judged only on its acceptance criteria.

List every question you would need answered first. Look especially for:

1. An AC whose result you couldn't check with an automated test.
2. Behavior on errors, empty input, concurrency, timeouts or limits that no AC states.
3. A word whose meaning a reasonable person could disagree on.
4. An interface (signature, file format, payload) that is implied but not written down.
5. A file you'd need to change that isn't in `owns`.
6. A conflict with `CLAUDE.md`, a spec in `depends_on`, or a decision in `docs/decisions/`.
7. Something in Scope that is really two features, or something likely to be
   built that Out of scope doesn't exclude.

Don't list questions the spec already answers. If you have no questions, the
spec is ready.
