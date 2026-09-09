"""Run explicitly reviewed pilot imports, resuming by source mapping."""
import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.database.session import async_session
from app.models.models import SourceTitleMapping
from app.scripts.import_mwx_title import run


async def main(args):
    plans = json.loads(Path(args.plan).read_text("utf-8"))
    results = []
    output = Path(args.output)
    for plan in plans:
        source = "mwx-" + plan["parser"]
        async with async_session() as db:
            existing = await db.scalar(select(SourceTitleMapping).where(
                SourceTitleMapping.source_key == source, SourceTitleMapping.source_title_id == plan["url"]))
            if existing:
                results.append({"source": source, "title_id": existing.title_id, "status": "already_mapped"})
                output.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
                continue
        try:
            result = await run(argparse.Namespace(source=source, url=plan["url"],
                alias=plan.get("aliases", []), title_id=plan.get("title_id"), type=plan.get("type"),
                distinct_from_title_id=plan.get("distinct_from_title_id", []), apply=args.apply))
            results.append({**result, "status": "imported" if args.apply else "preview"})
        except (Exception, SystemExit) as exc:
            results.append({"source": source, "status": "failed", "error": str(exc)})
        output.write_text(json.dumps(results, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--apply", action="store_true")
    asyncio.run(main(parser.parse_args()))
