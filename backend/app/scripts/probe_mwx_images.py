"""Check actual image bytes of one MWX source, directly or through a running API."""
import argparse
import asyncio
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from PIL import Image

from app.api.mwx import mwx_image
from app.services.chapter_providers import chapter_provider_registry


async def run(args):
    async with httpx.AsyncClient(timeout=60) as client:
        if args.title_id:
            response = await client.get(f"{args.api}/api/catalog/{args.title_id}/chapters", params={"source": args.source})
            response.raise_for_status()
            chapters = response.json()
            assert chapters, "No chapters returned"
            for chapter in chapters:
                response = await client.get(f"{args.api}/api/catalog/release/{chapter['release_id']}/pages")
                response.raise_for_status()
                payload = response.json()
                pages = payload["pages"]
                print("release", chapter["release_id"], "pages", len(pages))
                for index, url in enumerate(pages, 1):
                    assert "/api/mwx/images/" in url
                    response = await client.get(args.api + urlsplit(url).path)
                    response.raise_for_status()
                    inspect(index, response.content)
        else:
            provider = chapter_provider_registry.get(args.source)
            chapters = await provider.get_chapters(args.url, languages=frozenset({provider.language}))
            pages = await provider.get_pages(chapters.items[0].source_id)
            print("chapter", chapters.items[0].source_id, "pages", len(pages.pages))
            for index in sorted({0, len(pages.pages) // 2, len(pages.pages) - 1}):
                response = await mwx_image(pages.pages[index].rsplit("/", 1)[1])
                inspect(index + 1, response.body)


def inspect(index, data):
    with Image.open(BytesIO(data)) as image:
        size = image.size
        image.verify()
    print("page", index, "bytes", len(data), "dimensions", size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="mwx-mangabuff")
    parser.add_argument("--url")
    parser.add_argument("--title-id", type=int)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if not args.url and not args.title_id:
        parser.error("Supply --url or --title-id")
    asyncio.run(run(args))
