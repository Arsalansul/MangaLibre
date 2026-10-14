---
name: MangaLibre
description: A dark editorial reading room where manga covers and reading data form a personal ledger.
colors:
  reading-room: "#0e1512"
  warm-paper: "#e7e1d2"
  paper-ink: "#171713"
  soft-ivory: "#e9e7d9"
  rust-red: "#a23a25"
  bright-rust: "#d56447"
  charcoal-card: "#151a17"
  quiet-surface: "#242722"
  hairline: "#3e3b34"
  muted-copy: "#aaa99f"
  danger: "#e2523f"
  success: "#65b785"
typography:
  display:
    fontFamily: "Amethysta, Iowan Old Style, Palatino Linotype, Book Antiqua, Georgia, serif"
    fontSize: "clamp(2.6rem, 5vw, 4.75rem)"
    fontWeight: 400
    lineHeight: 0.95
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Amethysta, Iowan Old Style, Palatino Linotype, Book Antiqua, Georgia, serif"
    fontSize: "clamp(1.9rem, 4vw, 3rem)"
    fontWeight: 400
  body:
    fontFamily: "PT Sans, Segoe UI, sans-serif"
  label:
    fontFamily: "PT Sans, Segoe UI, sans-serif"
    fontSize: "0.8rem"
rounded:
  control: "2px"
spacing:
  xs: "0.5rem"
  sm: "0.75rem"
  md: "1rem"
  lg: "1.5rem"
  xl: "2.1rem"
  section: "4.6rem"
components:
  button-primary:
    backgroundColor: "{colors.rust-red}"
    textColor: "#fff8ec"
    rounded: "{rounded.control}"
    padding: "0.5rem 1rem"
  button-secondary:
    backgroundColor: "{colors.quiet-surface}"
    textColor: "{colors.soft-ivory}"
    rounded: "{rounded.control}"
    padding: "0.5rem 1rem"
  input:
    backgroundColor: "#111613"
    textColor: "{colors.soft-ivory}"
    rounded: "{rounded.control}"
    padding: "0.5rem 0.75rem"
  card:
    backgroundColor: "{colors.charcoal-card}"
    textColor: "{colors.soft-ivory}"
    rounded: "{rounded.control}"
---

# Design System: MangaLibre

## Overview

**Creative North Star: "The Reader's Ledger"**

MangaLibre is a dark editorial reading room: atmospheric, bookish, and practical. Warm paper surfaces interrupt a near-black green environment like pages laid open on a desk. Covers, reading history, and measured typography provide the identity; decoration stays subordinate to reading.

The system is flat by default. Hairline rules, tonal shifts, and generous rhythm organize information, while restrained paper texture and occasional ambient depth mark special reading moments. Technical settings remain quiet and follow reading data rather than competing with it.

**Key Characteristics:**

- Dark reading-room canvas with warm paper focal surfaces.
- Bookish serif display type paired with a practical sans-serif body.
- Rust red used rarely for action, emphasis, and reading intensity.
- Square 2px controls, hairline borders, and cover-led composition.
- Responsive editorial grids that become clear vertical sequences on mobile.

## Colors

The main canvas is Reading Room (`#0e1512`) with Soft Ivory (`#e9e7d9`) text. Charcoal Card (`#151a17`) and Quiet Surface (`#242722`) create hierarchy without floating-card effects; Hairline (`#3e3b34`) supplies structural rules.

Warm Paper (`#e7e1d2`) with Paper Ink (`#171713`) is reserved for page-like focal areas. Rust Red (`#a23a25`) is the core accent; Bright Rust (`#d56447`) is used where accessible link and focus contrast is needed. Danger (`#e2523f`) and Success (`#65b785`) keep semantic meaning distinct from the brand accent.

**The Rare Rust Rule.** Use rust for the primary action, a key word, progress intensity, or a small brand mark; large fields of rust dilute its editorial force.

## Typography

Amethysta, backed by old-style serif fallbacks, carries brand marks, headings, and large reading statistics. PT Sans with Segoe UI fallback carries navigation, controls, descriptions, metadata, and settings. Headings are regular weight with tight `-0.025em` tracking; oversized statistics use tabular numerals and may tighten to `-0.04em`.

Display sizes are fluid rather than a dense preset scale: profile titles use `clamp(2.6rem, 5vw, 4.75rem)`, section headings use `clamp(1.9rem, 4vw, 3rem)`, and the ledger's main number expands to `clamp(4.8rem, 10vw, 9.4rem)`. Body copy favors compact sizes and relaxed line heights around `1.5–1.6`.

**The Two Voices Rule.** Serif type expresses identity, titles, and reading quantities; sans-serif type explains, labels, and operates. Do not add a third typographic voice.

## Layout

Primary pages use centered fluid containers: profile content is `min(100% - 2rem, 1320px)`, while shared wide chrome reaches `1540px`. Editorial surfaces use asymmetric grids rather than equal card matrices: the profile ledger is approximately `1.7fr / .65fr`, analysis is `.82fr / 1.18fr`, and settings are `.65fr / 1.35fr`.

Sections breathe vertically, typically beginning after `4.6rem`; dense internal groups use `0.5rem–1.5rem`, and signature panels use fluid padding. At `820px`, complex grids collapse to one column while summary statistics may remain in a three-column strip. At `520px`, the ledger becomes edge-to-edge and its statistics stack. The home surface shifts at `900px` and becomes single-column at `640px`.

**The Reading First Rule.** Lead with covers, continuation, or personal reading evidence; place account and technical actions below the reading narrative.

## Elevation & Depth

The system is flat and structural. Depth comes from warm paper against dark surroundings, image contrast, and one-pixel borders—not stacks of generic shadows. The profile ledger alone settles from `0 7px 16px rgba(0,0,0,.16)` to `0 18px 44px rgba(0,0,0,.28)`, and hero artwork may use a restrained inset vignette.

**The Paper Has Weight Rule.** Reserve ambient shadow and texture for page-like or hero focal surfaces; routine cards, forms, and settings remain flat.

## Shapes

Controls and shared cards use a nearly square `2px` radius. Signature editorial panels, covers, tracks, heatmap cells, and rules are square. Circular geometry is exceptional and functional, such as a status dot—not a general card or button treatment.

Hairline borders are the primary separator. Controls maintain at least a `44px` touch target where they stand alone or carry icons.

## Components

- **Primary button:** Rust Red fill, warm ivory label, medium sans weight, `0.5rem 1rem` padding, and 2px corners. Hover deepens to `#b94a31`.
- **Secondary button:** Quiet Surface fill, Hairline border, ivory label, and 2px corners. Hover strengthens the border to `#726658`.
- **Input and select:** `#111613` field, Hairline border, ivory text, muted placeholder, and 2px corners. Focus uses an explicit warm border plus the global Bright Rust outline.
- **Card:** Flat Charcoal Card surface with 2px corners; use borders or tonal separation instead of default shadow.
- **Site header:** Translucent near-black (`rgba(12,18,15,.97)`) with a bottom hairline; the serif wordmark carries a small rust accent.
- **Cover shelf:** Unrounded 2:3 images, horizontally scrollable with snap behavior. Hover motion is a restrained scale from `1` to `1.035` and restores full saturation.
- **Reading ledger:** A warm paper main field paired with a dark stacked statistic rail. Large tabular numerals and quiet labels make personal reading data the visual subject.
- **Taste onboarding:** A warm-paper questionnaire with a narrow dark folio margin. Genre and theme choices form a ruled editorial index rather than pills or floating cards; selected rows invert to charcoal, while rust remains reserved for progression.
- **Personal recommendation shelf:** A cover-led horizontal shelf placed after active reading and before global popularity. Every cover carries a short textual reason and a quiet, keyboard-accessible “not interested” action; no synthetic match percentage is shown.
- **Activity heatmap:** Square cells progress from dark green-charcoal through earthy brown to rust; retain a text legend and horizontal scroll for narrow viewports.

**The Hairline Structure Rule.** Prefer a one-pixel rule or a tonal plane change before adding containers, pills, or shadow.

## Do's and Don'ts

- **Do** let manga covers and real reading data provide color and personality.
- **Do** preserve generous editorial rhythm around compact metadata and controls.
- **Do** keep focus visible with the 2px Bright Rust outline and 3px offset.
- **Do** disable decorative transitions when `prefers-reduced-motion` is active.
- **Do** turn multi-column editorial layouts into a legible vertical sequence on mobile.
- **Don't** use gradients as decoration; the implemented gradients are limited to paper grain and loading shimmer.
- **Don't** round panels into soft dashboard cards or introduce pill-shaped primary controls.
- **Don't** use rust as ordinary body text on the dark canvas; use Bright Rust for accessible links.
- **Don't** elevate settings, providers, or routine forms above reading content.
- **Don't** invent ratings, popularity figures, or other unsupported evidence to fill the layout.
