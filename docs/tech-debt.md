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

### 1. The memory canary still prices the allocator it no longer runs on

Half fixed, and the remaining half cannot be done from a development machine.

`core/allocator.py` freezes glibc's mmap threshold at 2 MiB, so a freed page
image goes back to the kernel instead of staying on the worker's arena. That
removes the mechanism behind the 660 MiB, but it leaves `RSS_THREAD_COST` in
`services/canaries.py` at 16 MiB a thread -- a slope measured on the old
allocator. A full pool now buys about 750 MiB of allowance for a process that
should not need it, the limit clamps at `RSS_HARD_LIMIT`, and the memory
canary on a saturated container is that one constant and nothing finer.

Do not tighten `RSS_THREAD_COST` by guessing, and do not measure it here. The
number is the slope of a ramp taken on production under a known load, and what
sets the slope is the size distribution of real page bodies on eighteen real
CDNs; a dev container walking a few titles allocates something else. Guessing
low is worse than leaving it loose, because of the adoption branch in
`_check_process_memory`: a constant set too strict alerts once, then adopts the
saturated reading as the new floor and goes quiet for the life of the process.

The procedure, on production, after deploying the freeze:

1. Confirm the container got it. `docker logs mangalibre-backend-1 2>&1 |
   grep -F 'Allocator:'` -- an image with no `mallopt` warns instead, and every
   number below would then be measuring the old allocator.
2. Wait out `RSS_WARMUP`, sixty minutes, so a floor is taken.
3. Reproduce measurement 5's load: 64 chapters read at once spread over all
   sixteen registered sources, with the scheduled passes running.
4. Harvest `grep -F 'Memory:'` across the ramp. Those lines carry every
   variable in the model, which is where the original fifteen points came from.
5. Re-derive the slope, then keep the same margin argument the constant's own
   comment makes -- the deciding case is a floor taken mid-ramp, by a process
   that never sees a quiet hour, still staying under the limit at saturation.

Then replace the fifteen points the ramp test in `test_canaries.py` pins,
keeping the old ones in its docstring: they are the only record that the
allocator was ever configured differently. Re-check `RSS_HARD_LIMIT`
in the same commit -- its handover at about 52 threads is a function of the
slope. And expect that the affine thread term may not survive: with the ratchet
stopped, retention tracks peak concurrent large allocations rather than threads
ever created, and a thread term may reduce to stacks and interpreter state.

Not a way out of that: replacing the thread term with a bound derived from
config. `MWX_IMAGE_CONCURRENCY` times `MAX_IMAGE_BYTES`, doubled for the
`bytearray` to `bytes` copy, is 1.28 GiB -- larger than `RSS_HARD_LIMIT`, so
an allowance built from it detects nothing at all.

Capping the arena count is **not** the fix, and the note this entry used to
carry saying it was has been removed. Measured in the runtime image at 48
threads: `M_ARENA_MAX=4` retained 63 MiB against 48 for doing nothing, because
fewer arenas means each one's high-water mark is larger. `M_ARENA_MAX=16` gave
37 MiB. Freezing the threshold gave 5 MiB.

### 2. `source_feeds.py` never stamps a title it failed to find

A title that 404s on a source is asked for again every single pass, forever,
because nothing records that the source was already asked. The cost is one
wasted request per permanently-missing title per pass, and it grows with the
catalogue.

### 3. `teams.py:750` selects and then inserts

Two requests arriving together both see "no row", both insert, and the second
gets an `IntegrityError` that reaches the client as a 500. Wants an upsert, or
the `IntegrityError` caught and turned into a re-select.

### 4. Four settings documented in `.env.example` cannot actually be set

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

### 5. `admin.py` error handling gaps

- `:322` and `:412` -- an `IntegrityError` reaches the client as a 500.
- `:315` and `:552` -- no `wait_for` around a call that can hang.
- `:528`, `:622`, `:634`, `:647`, `:660` -- no dedup claim, so two admins
  clicking at once both do the work.

### 6. Authenticated writes hold the DB session across object storage I/O

A Tier 4 write keeps its session open while `storage.put` / `storage.delete`
talks to the bucket, so a slow bucket occupies a connection from a small pool.
Sites: `teams.py:312`, `:322`, `:472`, `:558`, `:893`, `:964`, `:1040`, and
`uploads.py:48`.

### 7. An unregistered source is offered as available, then 404s

`is_available` is computed without checking that `source_key` is in the provider
registry, so the catalogue offers the reader a source that cannot be opened.
Either filter it out of the picker or make `is_available` ask the registry.

### 8. `CHAPTER_PROVIDER` is not checked against the registry at boot

A typo in the setting boots cleanly and surfaces at first use, once per reader:
`api/catalog.py` turns it into a 503, and `services/sync_service.py:114` turns
it into a 500 on the admin sync routes. `core/config.py`'s own validator is
titled "Fail the boot instead of the visitor" and this is exactly that class of
defect -- but it cannot go there, because `config.py` cannot import the
registry that would answer the question; the registry imports `config`. It
belongs at the bottom of `services/chapter_providers/__init__.py`, after
registration, where both are already in hand.

Small. Doing it makes the `LookupError` branch in `get_chapter_pages` dead
code -- delete it in the same commit, or the runtime catch becomes the
permanent answer by default.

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
