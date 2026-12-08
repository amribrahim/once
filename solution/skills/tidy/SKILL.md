---
description: Clean the project's instruction files (CLAUDE.md, .claude/rules, AGENTS.md) and the once memory - remove repeats, fix stale paths, resolve lines that contradict each other, retire what never mattered.
disable-model-invocation: true
---

Make the project's instructions shorter and free of contradictions. Never add a line; only replace, merge or remove.

1. Run `once repair` (paths that git says were renamed are updated in place), then `once tidy` (exact repeats are removed), then `once status`. Each in a Bash call of its own.
2. For every near-duplicate that is reported: keep the clearer line. Remove the other with `once rewrite` and {"file", "line", "new": "", "because"}.
3. For every pair of lines that contradict each other: ask the person which one holds, then replace the loser in place with `once rewrite` (or `once end <id> --because "..."` if it lives in memory).
4. For every "Stale" line with nothing to repair it to: ask the person whether the rule still makes sense. Correct it in place or remove it.
5. For every "Unused" entry: ask the person. `once end <id> --because "never needed"` or `once keep <id>`.
6. Finish with one short list: what was removed, what was replaced, what is still open. Every change is recorded in `.once/history.md`.
