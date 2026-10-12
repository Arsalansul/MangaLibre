# ReManga catalogue migration

The gzip JSONL bundle contains the completed local ReManga catalogue pass.
It carries metadata snapshots and stable source identities, not local database
primary keys. The importer maps existing production titles through their other
source mappings and allocates new production IDs for new titles.

Export locally from the backend container:

```powershell
docker compose exec -T backend python -m app.scripts.migrate_remanga_seed `
  export /app/.tmp-remanga-seed.jsonl.gz
New-Item -ItemType Directory -Force migration\remanga | Out-Null
docker cp webmanga-backend-1:/app/.tmp-remanga-seed.jsonl.gz migration\remanga\remanga-seed.jsonl.gz
```

Copy `migration/remanga/remanga-seed.jsonl.gz` to the server, rebuild the
backend image, and run the importer from a one-off backend container before
restarting the service onto that image.

The old backend does not register ReManga, so a zero-overlap deployment can
keep it serving while the new image imports the bundle. Restart the backend
only after the importer succeeds:

```bash
cd /opt/mangalibre/MangaLibre
git pull --ff-only

docker compose -f docker-compose.yml -f docker-compose.prod.yml build backend

docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  psql -v ON_ERROR_STOP=1 -U webmanga -d webmanga \
  < ops/fixes/repair-parser-issues-32-33.sql

docker compose -f docker-compose.yml -f docker-compose.prod.yml run --rm \
  -v "$PWD/migration/remanga/remanga-seed.jsonl.gz:/tmp/remanga-seed.jsonl.gz:ro" \
  backend python -m app.scripts.migrate_remanga_seed \
  import /tmp/remanga-seed.jsonl.gz

docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d backend
```
