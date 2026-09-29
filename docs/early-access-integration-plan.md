# Plan

MangaLibre will add team-scoped early access through provider-neutral entitlements. Boosty membership will be proven through Telegram groups managed by Boosty's official bot; VK Donut will use VK's official API and callbacks.

This is a temporary implementation plan. Delete it after every checklist item has shipped and the permanent operator/team-owner documentation replaces it.

## Scope
- In: external account linking, team subscription providers, access levels, early-access dates, server-side chapter protection, owner/admin UI, documentation, tests and staged rollout.
- Out: taking payments inside MangaLibre, DRM, watermarking, preventing screenshots or recipients from redistributing images.

## Action items
[x] Add optional Telegram account linking through the existing MangaLibre bot.
[x] Add optional VK account linking through VK ID OAuth 2.1 with PKCE.
[ ] Add provider-neutral team access levels and user entitlements.
[ ] Add a verified Boosty-to-Telegram-group connection wizard for team owners.
[ ] Add a verified VK Donut community connection and Callback API processing.
[ ] Add per-team default early-access duration and per-release date overrides.
[ ] Enforce access on chapter metadata, page-list and stored-page routes.
[ ] Add subscriber-facing locked states, opening dates and provider calls to action.
[ ] Write detailed owner instructions for Boosty/Telegram and VK Donut setup.
[ ] Add reconciliation jobs, diagnostics, audit history and staged rollout controls.

## Open questions
- Which VK Donut subscription properties will map to future multi-level access?
- Should team editors be allowed to change monetization settings, or owners only?
- What grace period should apply when Telegram or VK is temporarily unavailable?
