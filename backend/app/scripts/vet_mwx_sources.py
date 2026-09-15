"""Bounded live checks of supplied parsers; never enables sources or writes DB."""
import argparse
import asyncio
import json
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

from app.services.chapter_providers.mwx import MwxEngine, MwxChapterProvider, PARSER_DIR
from app.services.mwx_transport import fetch_public, source_headers
from app.vendor.mwx.engine import test_link

NOVELS = {"ranobe-me", "ranobes", "ruranobe", "works-novel", "ranobelib"}
OUTPUT = Path("/app/mwx-probe-results")


def probe(parser):
    result = {"parser": parser, "stage": "metadata"}
    if parser in NOVELS:
        return {**result, "status": "unsupported", "error": "Text/FB2 source, not chapter images"}
    engine = MwxEngine(parser, hosts=None, timeout=15)
    try:
        config = engine.source.data
        metadata = engine.manga(test_link(engine.source, "manga_complete"))
        result["metadata"] = metadata
        result["stage"] = "chapter"
        chapter = metadata["chapters"][-1]
        pages = engine.chapter(chapter["link"])
        result["pages"] = pages
        result["sample_chapter"] = chapter
        result["stage"] = "images"
        image_hosts = set()
        checked = []
        for index in sorted({0, len(pages) // 2, len(pages) - 1}):
            data, url, media = fetch_public(engine.client, pages[index], hosts=None,
                headers=source_headers(config, config.get("chapter_complete")), image=True, visited=image_hosts)
            with Image.open(BytesIO(data)) as image:
                size = image.size
                image.verify()
            checked.append({"index": index, "bytes": len(data), "size": size})
        result["stage"] = "cover"
        # Covers get their own observed hosts because they usually have their
        # own CDN, and the proxy allows a cover host only if it is listed
        # (MwxChapterProvider.fetch_cover). Fetched rather than parsed so the
        # redirect hops are seen, which is how image_hosts is collected too.
        cover_hosts = set()
        if metadata.get("cover"):
            data, _, _ = fetch_public(engine.client, metadata["cover"], hosts=None,
                headers=source_headers(config, referer=config["host"]), image=True, visited=cover_hosts)
            checked.append({"cover": True, "bytes": len(data)})
        spec = {"parser": parser, "name": str(config["title"]),
                "language": {"cn": "zh", "jp": "ja"}.get(config["language"], config["language"]),
                "html_hosts": sorted(engine.visited), "image_hosts": sorted(image_hosts),
                "cover_hosts": sorted(cover_hosts), "enabled": False}
        result.update(spec=spec, checked=checked, stage="numbering")
        provider = MwxChapterProvider(spec)
        result["normalized_chapters"] = len(provider.chapters_from_metadata(metadata))
        result["status"] = "ok"
    except Exception as exc:
        result.update(status="failed", error=f"{type(exc).__name__}: {exc}")
    finally:
        result["html_hosts"] = sorted(engine.visited)
        engine.close()
    return result


async def main(args):
    OUTPUT.mkdir(exist_ok=True)
    semaphore = asyncio.Semaphore(3)
    async def worker(parser):
        async with semaphore:
            proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "app.scripts.vet_mwx_sources",
                "--worker", parser, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=100)
                result = json.loads(stdout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.communicate()
                result = {"parser": parser, "status": "timeout", "error": "100-second source budget exceeded"}
            except Exception as exc:
                result = {"parser": parser, "status": "failed", "error": str(exc)}
            (OUTPUT / f"{parser}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf-8")
            print(json.dumps({k: result.get(k) for k in ["parser", "status", "stage", "error"]}, ensure_ascii=False), flush=True)
    parsers = args.source or [p.stem for p in sorted(PARSER_DIR.glob("*.json"))]
    await asyncio.gather(*(worker(parser) for parser in parsers))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker")
    parser.add_argument("--source", action="append")
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(probe(args.worker), ensure_ascii=False))
    else:
        asyncio.run(main(args))
