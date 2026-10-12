---
name: webmanga-source-ops
description: Diagnose and repair MangaLibre parser, provider, source-mapping, catalog-import, chapter-list, and page-retrieval failures without corrupting multi-source identity or masking upstream outages.
---

# MangaLibre source operations

Use this skill for a failure tied to MangaDex, MWX, Nyora, MangaPDF, ReManga, MangaBuff, or another catalog/chapter source. Use `$webmanga-data-repair` as well when correcting persisted rows is part of the remedy.

## Classify before changing code

Reproduce the smallest failing title/source pair and identify which boundary failed:

- listing or catalog discovery;
- title metadata extraction;
- local-title matching or source mapping;
- chapter listing and normalization;
- page discovery, proxying, or embedding;
- authentication, blocking, rate limiting, timeout, or upstream outage;
- stale local state left by an older parser.

Inspect the stored mapping, provider key and capabilities, source title identifier, latest refresh error, and the upstream response relevant to that boundary. Do not label a mapping error as a parser failure, or an upstream outage as bad local data.

## Provider invariants

- Keep source-specific parsing and identifiers in the provider adapter.
- Return `SourceChapter`, `ChapterBatch`, `ChapterPages`, and other neutral contracts rather than leaking raw payloads into shared synchronization.
- The mapping identifier must be exactly what that provider's `get_chapters` accepts: some sources use a URL, others an opaque ID.
- Preserve source mappings, logical chapters, and source releases as separate identities. Never repair one source by assigning another source's identifier.
- Respect declared capabilities for pages, embedding, proxying, languages, metadata-only behavior, and pagination.
- Preserve bounded concurrency, provider timeouts, retry budgets, rate limits, and the last valid local snapshot. A caller timing out must not silently create unbounded blocking work.
- Treat parsing of untrusted upstream HTML and JSON defensively; never log credentials, cookies, full page bodies, or user data.

## Fix and verify

Prefer a parser or normalization fix when the source format changed for all affected titles. Use a scoped mapping/data repair only when persisted historical identifiers are wrong and the current parser cannot safely infer the correction.

Add a regression fixture or mocked response that represents the observed upstream shape. Run the narrow provider test and the synchronization/refresh tests affected by the boundary. Verify both the failing case and a healthy title from the same source so a narrow repair does not break ordinary parsing.

When a GitHub `parser-error` issue exists, preserve its title/source fingerprint semantics. Testing must not create or close real issues. External issue mutation and production refreshes require explicit user authorization.

Report separately: root cause, code change, any required data repair, affected title/source scope, tests run, and remaining upstream uncertainty.
