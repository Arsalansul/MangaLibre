# Technical debt

Everything known to be wrong or unfinished, written down so it stops living in
one person's head. An item is here because it is real and was deliberately not
fixed at the time -- not as a wish list. When one is fixed, delete its entry in
the same commit; a debt list nobody prunes is read by nobody.

Line numbers drift. They are a starting point for a grep, not an address.

The ranked section is ranked. The rest are not -- pick by what you are already
touching.

---

## Next up, in order

### 1. Glibc arena count is most of the resident memory

About 660 MiB of the backend's 772 MiB RSS is glibc holding per-thread malloc
arenas it will never give back. Sixteen cores means up to 128 arenas, and the
blocking pool plus the image proxies touch enough of them to keep all of it
mapped.

The fix is `mallopt(M_ARENA_MAX, n)` through `ctypes` at the top of `lifespan`,
before the `ThreadPoolExecutor` is created -- **not** `ENV MALLOC_ARENA_MAX` in
the Dockerfile, which is read before the process starts and would apply to
anything else in the image too. Start at 4-8 and measure `/api/mwx/images`
latency either side of the change: fewer arenas means more lock contention
between the threads that allocate, and that route is where it would show.

### 2. `get_chapter_pages` has no timeout

`api/catalog.py:513` calls `page_list_cache.get_or_fetch` with nothing bounding
it, while its neighbour `get_source_release_pages` (`:559`) wraps the same call
in `asyncio.wait_for(..., 12)`. A source that hangs holds the request open for
as long as the provider's own deadline allows -- 90 seconds for an MWX walk.

Its own commit. It is not the same defect as the one fixed in `f49c359`: since
that commit the walk's result is kept whether or not the reader is still there,
so adding the bound here now costs nothing.

### 3. `source_feeds.py` never stamps a title it failed to find

A title that 404s on a source is asked for again every single pass, forever,
because nothing records that the source was already asked. The cost is one
wasted request per permanently-missing title per pass, and it grows with the
catalogue.

### 4. `teams.py:750` selects and then inserts

Two requests arriving together both see "no row", both insert, and the second
gets an `IntegrityError` that reaches the client as a 500. Wants an upsert, or
the `IntegrityError` caught and turned into a re-select.

### 5. Four settings documented in `.env.example` cannot actually be set

`docker-compose.yml` passes an explicit allowlist under `environment:` -- there
is no `env_file:` -- so a variable set in `.env` but not listed there never
reaches the container. These are commented out in `.env.example` as if they
were knobs, and are not:

- `PROXY_MANGADEX_COVERS`
- `SHIKIMORI_USER_AGENT`
- `TELEGRAM_ALERT_COOLDOWN_SECONDS`
- `PAGE_LIST_CACHE_TTL`

Either pass them through or stop documenting them. `docker-compose.prod.yml` is
not to be edited as part of this.

### 6. `admin.py` error handling gaps

- `:322` and `:412` -- an `IntegrityError` reaches the client as a 500.
- `:315` and `:552` -- no `wait_for` around a call that can hang.
- `:528`, `:622`, `:634`, `:647`, `:660` -- no dedup claim, so two admins
  clicking at once both do the work.

### 7. Authenticated writes hold the DB session across object storage I/O

A Tier 4 write keeps its session open while `storage.put` / `storage.delete`
talks to the bucket, so a slow bucket occupies a connection from a small pool.
Sites: `teams.py:312`, `:322`, `:472`, `:558`, `:893`, `:964`, `:1040`, and
`uploads.py:48`.

### 8. An unregistered source is offered as available, then 404s

`is_available` is computed without checking that `source_key` is in the provider
registry, so the catalogue offers the reader a source that cannot be opened.
Either filter it out of the picker or make `is_available` ask the registry.

---

## Data and catalogue

- **Candidate backlog: ~181,661 rows** in `mwx_catalog_candidates`. A scheduler
  job works through them; whether it can ever catch up at the current rate has
  not been measured.
- **`mwx_catalog_candidates` should be `source_catalog_candidates`.** The table
  stopped being MWX-only a long time ago. Rename with a migration; nothing
  outside `models.py` reads the name.
- **4 `ambiguous` mangafreak rows** never resolved.
- **Junk author rows** predating the current normalisation. Do not bulk delete
  -- identify and merge.
- **The MangaDex dedup keeps the wrong upload:** when two uploads of one chapter
  compete it keeps the one with worse metadata.
- **MangaDex mapping coverage** has never been measured on production. The query
  exists; it needs running against the real database.

## Parsers and sources

- **A rating seed is read once and never re-read.** The scheduled pass drains
  `rating_seed_checked_at IS NULL` and stamps every title it looks at, which is
  what keeps the queue moving and also makes "asked once" permanent. Three
  things only a second stage can fix: a mapping that arrives *after* the check
  (6 titles today, and it grows); a title whose every source raised that day is
  stamped as if it had been answered; and `rating_seed_count` is the weight
  `rebuild_title_rating` uses, so a seed captured at 50 MangaDex votes
  permanently mis-weights a title that now has 5000. Shape when it is done: a
  second stage on the `source_sweep.due_mappings` pattern -- stage 1 as today,
  stage 2 `rating_seed_checked_at < now() - RATING_SEED_RETRY_AFTER ORDER BY
  rating_seed_checked_at`, with its own index. An `EXISTS` predicate is
  defensible in stage 2 and **not** in stage 1, where it would destroy the
  self-emptying partial index for the ~71000 titles that have no rating source.
- **`aggregate_rating_from_html`'s fallback runs three whole-page regexes.**
  When the `<meta itemprop>` pass finds nothing it looks for `ratingValue`,
  `ratingCount` and `bestRating` independently across the entire document, so
  the three numbers need not belong to the same `aggregateRating` object. No
  evidence it misfires on any source today -- the Manga Geko defect fixed in
  `03e96bf` looked like this and was not; the site publishes a real placeholder
  in real `<meta>` tags. Deliberately left alone because scoping the regexes to
  one object could silently drop sources that currently work, and nothing would
  report it.
- **mangahere parser correctness** -- known wrong, extent not established.
- **mangarawclub returns 6 rows** where a full chapter list is expected.
- **mangapdf's feed** was dropped after repeated failures and has not been
  re-probed since.
- **weebcentral allowlist gap:** `scans-hot.planeptune.us` serves pages the host
  allowlist refuses.
- **The tags-only recipe** has no source that implements it.
- **MWX `latest_link`** is parsed and then used nowhere.

## Cleanup

- **`sync_mangapdf_catalog.py` carries a third verbatim copy** of
  `normalize_title` / `title_names`. Three copies is where it stops being a
  coincidence.
- **`source_sweep.py:5` says "eighteen MWX sources"** and the number has since
  changed.
- **MWX builds absolute page URLs out of `NYORA_IMAGE_PUBLIC_URL`**, a setting
  named for something else, with a JWT `exp` of `+3600`. MangaDex now uses
  `public_image_url` for the same job; MWX should too.
- **`MWX_IMAGE_TOKEN_SECRET` should be split** from the value it currently
  shares.
- **Genre labels keep trailing punctuation** from the source.
- **`.env.example`'s getUpdates recipe** for finding a Telegram chat id does not
  work when the bot has privacy mode on, which is the default.
- **Traffic reaches the backend through more than one gateway.** Reducing that
  to one is the precondition for several other things on this list.
- **The idle worktree `.claude/worktrees/epic-jones-a794d0`** -- decide whether
  to remove it.

## To verify on production

- **`explain (analyze, buffers)` on the orphan queries** after a cold container
  start. They have only ever been measured warm.
- **mangabuff rollout, steps 2 and 3.** Step 1 shipped. Step 2 is removing
  `mwx-mangabuff` from `BACKGROUND_SYNC_EXCLUDED_KEYS` and restarting, but only
  after a clean day of single-digit `Signed in to mangabuff` lines. Step 3 is
  watching `sources_dropped` and the login counter afterwards. Rollback is
  putting the key back -- no code change. First confirm the key is still in
  `BACKGROUND_SYNC_EXCLUDED_KEYS` on production; it has not been checked since
  that deploy.

---

## Do not "fix" these

Each of these looks like a defect and is not. They are written down so the
reasoning does not have to be rediscovered by whoever notices them next.

- **Do not point `run_blocking` at `mwx_transport.py:205`.** It is not the same
  kind of call and the deadline would not mean there what it means elsewhere.
- **Do not change `main.py`'s `asyncio.timeout` / `CancelledError`
  interaction.** It reads oddly and is correct.
- **Do not change the `==` in the sweep's drop report.** It compares what it
  means to compare.
- **Do not add `deadline` to `fetch_public_async`, `SourceImageClient`, or
  `_fetch_image`'s retry.** Those are bounded by their callers, and a second
  deadline would have to be kept ordered against the first forever.
- **Do not let `SingleFlight` near image bytes.** The generic value type makes
  "one in-flight image fetch shared by N readers" look like the obvious next
  use. That dict would hold image bodies in memory. The answer is no -- page
  lists are a few hundred bytes of URLs, and that is the whole reason the
  primitive is safe where it is used.
- **Chapter page images are never cached**, anywhere, by anything: not in Redis,
  not in nginx, not on disk. `nginx/includes/app.conf` carries `proxy_cache
  off;` on the image routes for the day someone defines a zone above them.
