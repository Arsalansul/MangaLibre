"""Verify stored MWX releases, source picker API and actual proxied images."""
import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.database.session import async_session
from app.models.models import LogicalChapter, SourceRelease
from app.services.mwx_transport import normalize_public_url


async def main(args):
    imports = json.loads(Path(args.imports).read_text("utf-8"))
    results = []
    limit = asyncio.Semaphore(3)
    async def check(row):
        if not row.get("title_id"):
            return
        async with limit:
            result = {"source": row["source"], "title_id": row["title_id"]}
            try:
                parser = row["source"].removeprefix("mwx-")
                snapshot = json.loads((Path(args.snapshots) / (parser + ".json")).read_text("utf-8"))
                sample_url = normalize_public_url(snapshot["sample_chapter"]["link"], None)
                async with async_session() as db:
                    release = await db.scalar(select(SourceRelease).join(LogicalChapter).where(
                        LogicalChapter.title_id == row["title_id"], SourceRelease.source_key == row["source"],
                        SourceRelease.source_chapter_id == sample_url))
                    if not release:
                        raise ValueError("Sample chapter is absent from the database")
                    result["release_id"] = release.id
                async with httpx.AsyncClient(timeout=120) as client:
                    response = await client.get(f"{args.api}/api/catalog/{row['title_id']}/sources")
                    response.raise_for_status()
                    assert any(source["source_key"] == row["source"] for source in response.json())
                    response = await client.get(f"{args.api}/api/catalog/release/{release.id}/pages")
                    response.raise_for_status()
                    pages = response.json()["pages"]
                    assert len(pages) == len(snapshot["pages"]), "Unexpected page count"
                    result["pages"] = len(pages)
                    checked = []
                    for index in sorted({0, len(pages)//2, len(pages)-1}):
                        assert "/api/mwx/images/" in pages[index]
                        response = await client.get(args.api + urlsplit(pages[index]).path)
                        response.raise_for_status()
                        assert response.headers["content-type"].startswith("image/")
                        assert len(response.content) > 100
                        checked.append({"page": index+1, "bytes": len(response.content)})
                    result.update(status="ok", checked=checked)
            except Exception as exc:
                result.update(status="failed", error=str(exc))
            results.append(result)
            Path(args.output).write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
            print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.source:
        imports = [row for row in imports if row.get("source") in set(args.source)]
    await asyncio.gather(*(check(row) for row in imports))
    if any(row["status"] != "ok" for row in results):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--imports", required=True)
    parser.add_argument("--snapshots", default="/app/mwx-probe-results")
    parser.add_argument("--output", required=True)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--source", action="append")
    asyncio.run(main(parser.parse_args()))
