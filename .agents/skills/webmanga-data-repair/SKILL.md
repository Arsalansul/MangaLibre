---
name: webmanga-data-repair
description: Design, review, or apply narrowly scoped MangaLibre SQL data repairs with previews, invariants, idempotency, transactional safety, and explicit production authorization.
---

# MangaLibre data repair

Use this skill for correcting existing catalog, mapping, release, candidate, rating-seed, or user-visible rows. Startup schema evolution and repeatable schema backfills belong in `backend/init_db.py`, not `ops/fixes`.

## Diagnose read-only first

Identify the exact affected IDs and capture enough evidence to distinguish the bad state from a valid variant. Inspect every related identity before writing: local title, source key and identifier, source mapping, logical chapters, source releases, candidate queue rows, redirects/merges, and any derived metadata touched by the proposed repair.

State the expected row counts and post-repair invariants. Do not widen a repair from observed IDs to a pattern merely because the rows look similar.

## Repair file requirements

Keep reviewed repairs as a dated, purpose-specific SQL file under `ops/fixes/`. Follow the established safety shape where applicable:

- `\set ON_ERROR_STOP on`;
- one explicit transaction;
- constants or a visible `VALUES` table containing the approved IDs and old/new values;
- predicates that constrain both identity and expected old state;
- row-count checks that raise when an expected target is missing or ambiguous;
- safe handling of uniqueness conflicts and all dependent identifiers;
- notices or verification queries that make the result auditable;
- repeat execution either produces the same valid state or fails clearly without partial writes.

Do not interpolate shell strings into SQL, print secrets, disable constraints, or use broad `UPDATE`/`DELETE` statements without a reviewed preview. Do not modify historical Alembic revisions for a data repair.

## Verification and authorization

Validate syntax and logic against an isolated/restored database or a transaction that is rolled back when practical. Compare before/after counts and verify that chapters, pages, mappings, candidates, ratings, and title visibility still resolve through application paths relevant to the repair.

Creating a repair file does not authorize running it. Before production execution, identify the database/container, backup or recovery point, exact file and checksum/diff, expected rows, verification queries, and rollback strategy. Obtain explicit user authorization for the production mutation.

After application, report actual affected counts and verification results. Keep the repair file as operational history; do not delete it merely because it succeeded.
