---
name: webmanga-product-research
description: Research manga products, competitors, providers, or infrastructure vendors to inform a MangaLibre feature or product decision with current evidence and project-specific recommendations.
---

# MangaLibre product research

Use this skill for requests to examine MangaBuff, MangaLib, MangaNet, ReadManga, MangaDex, hosting/storage vendors, or comparable products and turn the findings into a MangaLibre decision. This skill informs design and architecture; it does not authorize copying protected assets or mutating external services.

## Establish evidence

Inspect the current external product or authoritative documentation when access is available, because UI, APIs, pricing, and limits change. Distinguish clearly between:

- directly observed behavior;
- claims from official documentation;
- implementation details confirmed in MangaLibre code;
- inference where the external implementation is not public.

Do not present inferred ranking formulas, traffic metrics, permissions, costs, or internal architecture as facts. Record the observation date when freshness matters and cite direct sources in the answer.

## Translate instead of copying

Describe the user problem and information architecture solved by each reference, then compare it with `PRODUCT.md`, `DESIGN.md`, existing MangaLibre data, and operational constraints. Recommend what to adopt, adapt, defer, or reject and explain why.

For a proposed feature, cover the parts that materially affect the decision:

- target reader/operator outcome;
- entry point and primary flow;
- important empty, loading, error, permission, and mobile states;
- data or API actually available in MangaLibre;
- privacy, moderation, copyright, abuse, or operational implications when relevant;
- smallest coherent release and later extensions.

Avoid feature parity lists and visual imitation. A competitor reference is evidence, not the product specification.

## Handoff

Use `$webmanga-design` when the conclusion becomes an interface design and `$webmanga-architecture` when it changes a durable system boundary. Keep verified findings separate from the final recommendation so later implementation can revisit either independently.
