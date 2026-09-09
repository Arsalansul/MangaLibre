Vendored from `mwx-pc-working-parsers/MWX-PC-working/mwx.py` and
`extras/direct-url/mangabuff.json` supplied with this project.
The files are vendored so Docker builds are self-contained. Mangabuff's original
JSON is unchanged. Additional parser copies in `parsers/` have credential and
unsupported headers removed. `sources.json` explicitly enables verified sources.
Only the parsing engine is used; its CLI, SQLite and download commands are not run.
`MangabuffEngine` overrides network transport with HTTPS host validation,
bounded responses and disabled redirects. Parser credentials are not used.

Local engine fixes: Unicode escapes, secondary chapter-feed host/path variables,
`chapters_from_page.next` pagination and failure on truncated iterators.
`MwxEngine` adds bounded public-address transport and UniComics page enumeration;
source-specific HTTP 404 at the end of Manga-shi pagination is treated as EOF.
