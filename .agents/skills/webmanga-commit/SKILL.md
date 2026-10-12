---
name: webmanga-commit
description: Prepare or create a MangaLibre git commit by reviewing the actual diff, running relevant checks, and following the repository's Conventional Commit style.
---

# MangaLibre commits

Use the working tree as the source of truth. Inspect `git status --short`, staged and unstaged diffs, and recent commit subjects. Do not include unrelated user changes or sensitive files.

## Message style

Use the repository's established form:

```text
<type>(<scope>): <imperative summary>
```

Common types are `feat`, `fix`, `chore`, `refactor`, `test`, and `docs`. Choose a narrow product or subsystem scope such as `reader`, `catalog`, `parsers`, `admin`, `collections`, `auth`, or `deploy`. Omit the scope only when no honest narrow scope exists.

Keep the subject concrete and describe the outcome, not the editing activity. Add a body only when it explains a non-obvious constraint, migration implication, or operational consequence.

## Before committing

- Run the checks required by `AGENTS.md` for the changed area and `git diff --check`.
- Verify that `.env`, credentials, private keys, database dumps, logs, uploads, and generated build output are not included.
- Do not stage files, create a commit, amend, push, or rewrite history unless the user requested that action.
- Never bypass hooks or checks merely to obtain a commit.

Report the commit hash and checks when a commit was requested and successfully created.
