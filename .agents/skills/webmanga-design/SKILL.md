---
name: webmanga-design
description: Design, redesign, or visually polish MangaLibre frontend interfaces while preserving its established editorial reading-room identity, responsive quality, accessibility, and reader-focused UX.
---

# MangaLibre design

Read `DESIGN.md` and the relevant existing page, components, and CSS before proposing or implementing visual changes. Treat the current design system as a product constraint, not loose inspiration. Read `PRODUCT.md` when the task changes hierarchy, navigation, onboarding, discovery, or the reading flow.

When external products are used as references, use `$webmanga-product-research` to establish what they actually do before designing. Borrow the solved interaction problem, not their surface composition: translate evidence through MangaLibre's product purpose, available data, and design system instead of reproducing a competitor screen.

## Preserve the visual identity

- Keep the dark editorial reading room, warm-paper focal surfaces, bookish serif display voice, practical sans-serif UI voice, rare rust accent, near-square controls, hairline structure, and cover-led composition defined in `DESIGN.md`.
- Do not replace this language with generic SaaS cards, excessive rounding, glassmorphism, gradients, floating panels, uniform centered layouts, or decorative effects unrelated to reading.
- Reuse existing tokens, primitives, components, spacing rhythms, and responsive patterns before adding variants.
- Preserve strong hierarchy and editorial composition. Simplifying implementation must not flatten the visual result or remove intentional atmosphere.
- Let manga artwork, covers, reading progress, and typography carry the page; decoration remains subordinate to content.

## Design the complete interaction

Account for loading, empty, error, long-content, permission, and constrained-data states, not only the ideal screenshot. Keep primary reading and discovery actions obvious without multiplying competing accents.

Design mobile intentionally rather than stacking desktop blocks mechanically. Check touch targets, navigation density, image cropping, line length, overflow, sticky elements, and the transition of editorial grids into a clear vertical sequence.

Preserve accessibility: semantic structure, keyboard operation, visible focus, useful accessible names, sufficient contrast, reduced-motion behavior, and information that does not depend on color alone.

## Visual verification

For a material UI change:

1. Run frontend type checking and relevant lint/build checks.
2. Exercise the affected states in a browser when the application can run.
3. Inspect screenshots at representative desktop and mobile widths and compare them with the intent in `DESIGN.md` and the surrounding product.
4. Check for accidental visual regression in shared header, cards, typography, spacing, image treatment, and reader flow.

Do not claim visual quality from code inspection alone when browser verification is available. If it is unavailable, state that limitation explicitly and avoid speculative redesign beyond the requested scope.
