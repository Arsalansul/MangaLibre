# Avatar frame lifecycle

PostgreSQL owns commercial data: localized copy, price, rarity, ordering and
sale status. Code owns rendering capability. A frame cannot be created or sold
until its renderer is present in the deployed application.

## Add a raster frame

1. Put the transparent WebP in `frontend/public/avatar-frames/`.
2. Add one entry to `backend/app/data/avatar_frame_renderers.json` with a new
   kebab-case `key`, incremented `version`, `kind: "raster"`, asset filename,
   portrait inset, `sizes: [96, 384, 768]` and the SHA-256 of the source asset.
3. Run the generator from the repository root:

   ```powershell
   python scripts/generate_avatar_frame_renderers.py
   ```

   It refuses missing assets, duplicate keys and stale hashes, generates physical
   versioned WebP derivatives (`slug-v{version}-96.webp`, `-384.webp`, `-768.webp`)
   with their hashes, then regenerates
   `frontend/src/generated/avatar-frame-renderers.ts`. Compact lists use 96px,
   shop cards use 384px, and profile/large previews use 768px.
4. Add optional frame-specific effects in `framed-avatar.module.css`. Without
   them the shared sheen and visibility policy still work.
5. Run focused backend tests, frontend type-check/build and `git diff --check`.
6. Deploy backend and frontend together.
7. In `/admin/avatar-frames`, choose **Добавить рамку**, select the newly
   deployed renderer and create the product. It is always created as `draft`.
8. Verify its large and compact previews, set price/copy/order, then explicitly
   change status to `active`.

## Add a code-native SVG frame

Follow the same lifecycle with `kind: "svg"` and no asset/hash. Implement the
SVG paths in `FramedAvatar` and styles in `framed-avatar.module.css` before
running the generator and deploying.

## Invariants and rollback

- `slug == render_key`; the database constraint enforces this so every public
  avatar surface can render the value stored on the user without a catalogue
  lookup.
- A purchase includes `render_key`, `render_version` and `asset_hash`; stale
  clients receive `409` before Libra is spent.
- Increment `version` whenever a renderer changes. The version is part of every
  generated asset URL, so browser and CDN caches cannot serve the previous art.
- Never activate a renderer before both application images are deployed.
- A rollback may keep owned products in PostgreSQL, but unsupported products
  are hidden from an older shop. Archive newly introduced products before a
  planned rollback; never delete ownership rows.
