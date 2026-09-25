# MWX chapter sources

MWX sources implement the same `ChapterProvider` contract as Nyora. Each enabled
source is registered under `mwx-<parser>`, its releases are stored in
`SourceRelease`, and it appears in the title source picker whenever that title
has readable releases from the source. Page URLs are returned through
`/api/catalog/release/{id}/pages` and proxied by signed `/api/mwx/images/{token}`
links; page bytes are not persisted locally.

The enabled allowlist is `backend/app/vendor/mwx/sources.json`. It contains exact
HTML, image and cover hosts discovered during an end-to-end check. Covers are a
list of their own because nine of the eighteen sources fetch them from a
different CDN than chapter pages, and MangaTown fetches them from MangaHere's --
so neither the image hosts nor the source's own domain can stand in for them. A
source whose CDN is sharded across numbered subdomains adds `image_host_shards`
(or `cover_host_shards`) entries such as `{"prefix": "c", "domain":
"mangabuff.ru"}`; the manifest carries no pattern syntax, and the dot boundary
and digits-only label are enforced in code (`HostAllowList` in
`mwx_transport.py`). HTML hosts are always exact: their normalized URLs are the
stored title identity. A cover whose host is not listed is answered 404 rather
than 502, because the verdict is permanent and only a 404 is cacheable — see the
`/api/mwx/covers/` block in `nginx/includes/app.conf`. The proxy also rejects
private DNS results, credentials in URLs, unexpected media types, responses over
20 MiB and unsigned or expired links. Parser cookies, authorization and API keys
are removed and never forwarded.

## Current result

Seventeen sources passed metadata, chapter numbering, source-picker API, page
extraction, and real proxy downloads for the first, middle and last sample page:

- Hentai2Read, Manga-shi, MangaBuff, MangaHere, MangaKatana, MangaLib;
- MangaNato, MangaPoisk, Manga Geko, MangaTown, Rawkuma, SeiManga;
- UniComics, WaManga, Weeb Central, YaoiLib and YaoiPoisk.

MangaBuff was the pilot source and had its own provider class until it was
folded into the manifest; `docs/mangabuff-pilot.md` described that arrangement
and is gone with it.

Disabled after live checks:

- `mangahub_cc`: initially passed, but repeated TLS handshake timeouts made the
  final proxy verification unreliable. Its stored releases remain hidden until
  the source is re-enabled and the backend restarts.
- `yagami`: passed the original sweep and has since stopped answering --
  repeated ReadTimeout on two separate probes, and no usable updates listing.
  Disabled rather than removed, so the 986 mappings it already matched survive
  and re-enabling costs nothing if the site comes back.
- `baozimh`: image CDN fails its TLS handshake.
- `mangachan`: returned bytes that were not a valid image.
- `mangafox`: current page parser found no images.
- Five ranobe/novel parsers return text or FB2 and need a text-reader provider.

Other supplied parsers that failed current metadata/chapter checks remain disabled.

## Maintenance

Run the bounded source sweep without database writes:

```sh
python -m app.scripts.vet_mwx_sources --source SOURCE
```

Preview/import one enabled source using `import_mwx_title`; existing matches must
be explicitly supplied with `--title-id`. New same-name works require each reviewed
collision as `--distinct-from-title-id`. Regular chapter refresh is handled by the
existing extra-provider scheduler. Automatic MWX metadata refresh is not included.
