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

Ranked by what it costs if it goes wrong, not by what it costs to fix: how much
of the site the failure takes with it, times how ordinary the conditions are
that trigger it. Where the fix is cheap enough that the ranking is the wrong
reason to skip it, the entry says so.

### 1. `upload_chapter` holds its transaction across every page it stores

Most of this entry is fixed, and most of what it used to say was wrong. Both
halves are worth keeping, because the wrong half is the intuition anyone
reading these routes arrives with.

The mechanism, measured on the site's own engine rather than reasoned about: a
session does not hold a pooled connection because it is open. It holds one from
its first query until the transaction ends, and checks another out on the next
query. The lever is the transaction boundary, not the session object.

That retires most of the sites this entry used to list. All four
`storage.delete` calls in `teams.py` already sit immediately after a commit and
hold nothing; the cover mirror in `create_team_title` is safe too, but only
because the commit above it happens to be the last thing that touches the
database -- an accident, so it now has a test. What the entry missed instead was `require_team_member`:
every route in the file sits behind it, it takes `Depends(get_db)` and runs two
queries, and FastAPI hands the route that same session -- so a connection was
already checked out before any handler's first line, however careful the handler
was. `core/team_auth.py` now ends that transaction before the route body runs,
which is what made the rest of the file's uploads connection-free.

What is left is `teams.py:837`. `ingest_chapter_archive` writes every page of
the archive to the bucket with a flushed release and its rows pending: the
longest hold in the file, one transaction across N round trips, and the one
place `release_connection` must not be used, because committing there would
publish a half-built chapter. The fix is to store the bytes before the
transaction exists -- split `ingest_chapter_archive` into a phase that writes
files and a phase that writes rows, and key the objects on the `uuid4().hex`
the route already generates at `:822` rather than on `release.id`. Existing
rows keep their `storage_key`, so there is no migration.

Still first because this is the shape that has already taken the site down
once. The release pages route held a pooled connection across an outbound
scrape; thirty readers on a source that had stopped answering emptied the
request pool, and everyone behind them got a pool timeout rendered as a 500.
Nothing about that was specific to scraping -- any slow thing on the far side
of a held transaction does it, and a bucket is a slow thing.

### 2. `teams.py:750` selects and then inserts

Two requests arriving together both see "no row", both insert, and the second
gets an `IntegrityError` that reaches the client as a 500. Wants an upsert, or
the `IntegrityError` caught and turned into a re-select.

No unusual conditions required -- two people clicking at once is the whole of
it -- and it is a 500 to a signed-in user every time it happens.

### 3. The memory canary still prices the allocator it no longer runs on

Half fixed, and the remaining half cannot be done from a development machine.

`core/allocator.py` freezes glibc's mmap threshold at 2 MiB, so a freed page
image goes back to the kernel instead of staying on the worker's arena. That
removes the mechanism behind the 660 MiB, but it leaves `RSS_THREAD_COST` in
`services/canaries.py` at 16 MiB a thread -- a slope measured on the old
allocator. A full pool now buys about 750 MiB of allowance for a process that
should not need it, the limit clamps at `RSS_HARD_LIMIT`, and the memory
canary on a saturated container is that one constant and nothing finer.

Third rather than first because it breaks nothing by itself: it is the alarm,
not the fire. But it is the alarm for the failure that has no other detector,
and it is currently set to go off long after the container would have died.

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

### 4. `CHAPTER_PROVIDER` is not checked against the registry at boot

A typo in the setting boots cleanly and surfaces at first use, once per reader:
`api/catalog.py` turns it into a 503, and `services/sync_service.py:114` turns
it into a 500 on the admin sync routes. `core/config.py`'s own validator is
titled "Fail the boot instead of the visitor" and this is exactly that class of
defect -- but it cannot go there, because `config.py` cannot import the
registry that would answer the question; the registry imports `config`. It
belongs at the bottom of `services/chapter_providers/__init__.py`, after
registration, where both are already in hand.

Ranked here on blast radius -- a wrong value means nobody on the site can open
a chapter -- and it needs a bad deploy to happen at all, which is why it is not
higher. But it is a few lines, so the ranking is the wrong reason to skip it:
do it when you are next in that file. Doing it makes the `LookupError` branch
in `get_chapter_pages` dead code; delete it in the same commit, or the runtime
catch becomes the permanent answer by default.

### 5. An unregistered source is offered as available, then 404s

`is_available` is computed without checking that `source_key` is in the provider
registry, so the catalogue offers the reader a source that cannot be opened.
Either filter it out of the picker or make `is_available` ask the registry.

Reader-visible and reader-confusing, but it costs one dead link, not a page.

### 6. `source_feeds.py` never stamps a title it failed to find

A title that 404s on a source is asked for again every single pass, forever,
because nothing records that the source was already asked. The cost is one
wasted request per permanently-missing title per pass, and it grows with the
catalogue.

Nothing is broken for a reader today. It is here because the cost is unbounded
in the catalogue's size and lands as request volume on sources that have
already shown they will drop us for it.

### 7. `admin.py` error handling gaps

- `:322` and `:412` -- an `IntegrityError` reaches the client as a 500.
- `:315` and `:552` -- no `wait_for` around a call that can hang.
- `:528`, `:622`, `:634`, `:647`, `:660` -- no dedup claim, so two admins
  clicking at once both do the work.

Same defects as items 1 and 2 in kind, one tier lower in consequence: the
surface is admin-only, and the people who hit it can be told what happened.

### 8. Four settings documented in `.env.example` cannot actually be set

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

Last because nothing fails: the operator turns a knob and the knob is not
connected. It ranks at all because the way that is discovered is during an
incident, by someone trying to turn one of them.

---

## Data and catalogue

- **Candidate backlog: ~181,700 rows** in `mwx_catalog_candidates`. A scheduler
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

## Cleanup

- **`sync_mangapdf_catalog.py` still carries its own `normalize_title` /
  `title_names`.** It is the last copy -- the others are gone, and
  `title_match.name_snapshot` exists precisely so callers holding only a name
  stop writing one. Point the script at it.
- **`source_sweep.py:5` says "eighteen MWX sources"** and the number has since
  changed; `vendor/mwx/sources.json` carries twelve.
- **MWX builds absolute page URLs out of `NYORA_IMAGE_PUBLIC_URL`**
  (`chapter_providers/mwx.py:813`), a setting named for something else, with a
  JWT `exp` of `+3600`. MangaDex now uses `public_image_url` for the same job;
  MWX should too.
- **Genre labels keep trailing punctuation** from the source.
- **`.env.example`'s getUpdates recipe** for finding a Telegram chat id does not
  work when the bot has privacy mode on, which is the default.
- **Traffic reaches the backend through more than one gateway.** Reducing that
  to one is the precondition for several other things on this list.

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
