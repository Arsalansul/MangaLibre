import asyncio
import json
import threading
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from app.api import mwx as api
from app.services.chapter_providers import chapter_provider_registry
from app.services.chapter_providers.base import SourceLimits
from app.services.chapter_providers import mwx as mwx_module
from app.services.chapter_providers.mwx import (
    MANIFEST, MwxChapterProvider, MwxEngine, UnexpectedSourcePageError, chapter_number,
    canonical_mwx_url, mwx_published_at,
)
from app.services.source_failures import (
    SourceFailure, SourceLoginRefused, SourceTitleRedirectedToSearch, blames_the_source, classify,
)
from app.services.mwx_transport import (
    HostAllowList, fetch_public, fetch_public_async, normalize_public_url, source_headers,
)
from app.vendor.mwx.engine import ParserError, apply_replace, get_string, load_source, parse_items
from app.services.title_match import title_names


def test_mwx_search_uses_parser_recipe_and_encodes_query(tmp_path):
    from app.vendor.mwx.engine import Engine, Source

    source = Source(tmp_path / "search.json", {
        "name": "Search fixture",
        "manga_search_complete": {
            "search_link": "https://example.test/search?q=$query$",
            "query_type": "GET",
            "add_manga": {
                "next": "<article>",
                "link": {"token1": "href=\"", "token2": "\""},
                "title": {"token1": "title=\"", "token2": "\""},
            },
        },
    })
    engine = Engine(source)
    requested = []
    engine.fetch = lambda url, section=None: (
        '<article>href="/manga/one" title="Первый тайтл"', url
    ) if not requested.append(url) else ("", url)

    assert engine.search("кот и пёс") == [{
        "link": "https://example.test/manga/one", "title": "Первый тайтл", "uniq": "one",
    }]
    assert requested == ["https://example.test/search?q=%D0%BA%D0%BE%D1%82+%D0%B8+%D0%BF%D1%91%D1%81"]


def test_mangabuff_catalog_accepts_href_before_card_class():
    spec = load_source("mangabuff", MANIFEST.parent / "parsers").data["manga_list_complete"]["add_manga"]
    html = """
        <div class="cards">
          <a href="https://mangabuff.ru/manga/example" class="cards__item" data-id="1">
            <div class="cards__img"></div>
            <div class="cards__name">Пример</div>
            <div class="cards__info">Манхва</div>
          </a>
        <ul class="pagination">
    """
    assert parse_items(html, spec, "https://mangabuff.ru/manga?page=1") == [{
        "link": "https://mangabuff.ru/manga/example",
        "title": "Пример",
        "uniq": "Пример",
    }]


SPEC = {"parser": "yagami", "name": "Yagami", "language": "ru", "html_hosts": ["read.yagami.me"],
        "image_hosts": ["read.yagami.me"], "cover_hosts": ["read.yagami.me"], "enabled": True}


@pytest.mark.parametrize("label,url,number,volume", [
    ("Том: 3 Глава:101", "https://example.org/chapter", "101", "3"),
    ("Chapters 105 eng li", "https://example.org/chapter", "105", None),
    ("Vol.01 Ch.001 Lucy", "https://example.org/chapter", "1", "01"),
    ("Shokugeki no Soma 180.2 Betsubara #7", "https://example.org/manga/x/c180.2/", "180.2", None),
    ("第 23 話", "https://example.org/chapter", "23", None),
    ("7.50 - bonus", "https://example.org/chapter", "7.5", None),
])
def test_actual_chapter_numbers(label, url, number, volume):
    assert chapter_number({"title": label, "link": url}) == (number, volume)


def test_mangarawclub_decimal_chapter_comes_from_the_slug():
    chapter = chapter_number({
        "title": "Chapters 7 5 eng li",
        "link": "https://www.mgeko.cc/reader/en/work-chapter-7-5-eng-li/",
    }, parser="mangarawclub")
    assert chapter == ("7.5", None)


def test_mangarawclub_prologue_zero_comes_from_the_slug():
    chapter = chapter_number({
        "title": "Chapters manga prologue 0 eng li",
        "link": (
            "https://www.mgeko.cc/reader/en/my-civil-servant-life-reborn-in-"
            "the-strange-world-chapter-manga-prologue-0-eng-li/"
        ),
    }, parser="mangarawclub")
    assert chapter == ("0", None)


def test_unicomics_keeps_negative_issue_number():
    chapter = chapter_number({
        "title": "X-Man #-1",
        "link": "https://unicomics.ru/comics/online/x-man-1995-marvel-000-1",
    }, parser="unicomics")
    assert chapter == ("-1", None)


def test_mangarawclub_ignores_coming_soon_placeholder():
    provider = MwxChapterProvider({
        "parser": "mangarawclub", "name": "Manga Geko", "language": "en",
        "html_hosts": ["www.mgeko.cc"], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://www.mgeko.cc/reader/en/work-chapter-coming-soon-eng-li/",
            "title": "Chapters coming_soon eng li",
        },
        {
            "link": "https://www.mgeko.cc/reader/en/work-chapter-7-eng-li/",
            "title": "Chapters 7 eng li",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["7"]


def test_mangarawclub_ignores_corrupt_unnumbered_chapter_slug():
    provider = MwxChapterProvider({
        "parser": "mangarawclub", "name": "Manga Geko", "language": "en",
        "html_hosts": ["www.mgeko.cc"], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": (
                "https://www.mgeko.cc/reader/en/the-prime-immortal-magic-chapter-"
                "https-www-toonix-xyzcdn-mangarawthe-prime-immortal-magicchapter-eng-li/"
            ),
            "title": "Chapters https:www.toonix.xyzcdn_mangarawthe prime immortal magicchapter eng li",
        },
        {
            "link": "https://www.mgeko.cc/reader/en/the-prime-immortal-magic-chapter-140-eng-li/",
            "title": "Chapters 140 eng li",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["140"]


def test_mangarawclub_ignores_injected_url_even_when_it_contains_a_number():
    provider = MwxChapterProvider({
        "parser": "mangarawclub", "name": "Manga Geko", "language": "en",
        "html_hosts": ["www.mgeko.cc"], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": (
                "https://www.mgeko.cc/reader/en/the-princess-is-evil-chapter-"
                "https-arenascans-net-the-princess-is-evil-68-eng-li/"
            ),
            "title": "Chapters https arenascans net the princess is evil 68 eng li",
        },
        {
            "link": "https://www.mgeko.cc/reader/en/the-princess-is-evil-chapter-180-eng-li/",
            "title": "Chapters 180 eng li",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["180"]


def test_mangakatana_decimal_suffix_is_a_sequence_identifier():
    assert chapter_number({
        "title": "Chapter 315.10: Turn Back the Pendulum 10",
        "link": "https://mangakatana.com/manga/bleach.47/c315.10",
    }, parser="mangakatana") == ("315.10", None)
    assert chapter_number({
        "title": "Chapter 315.01: Turn Back The Pendulum",
        "link": "https://mangakatana.com/manga/bleach.47/c315.1",
    }, parser="mangakatana") == ("315.1", None)


@pytest.mark.parametrize(("title", "link", "expected"), [
    (
        "Vol.7 Final Chapter: We're All Family After All [End]",
        "https://mangakatana.com/manga/chocolat-kubonouchi-eisaku.7276/v7c10",
        ("10", "7"),
    ),
    (
        "Chapter Extra v2 : From the Faraway Island [End]",
        "https://mangakatana.com/manga/dokonimo-nai-kuni.7012/c0-v2",
        ("0", "2"),
    ),
])
def test_mangakatana_reads_final_and_extra_identity_from_url(title, link, expected):
    assert chapter_number({"title": title, "link": link}, parser="mangakatana") == expected


def test_hentai2read_prologue_precedes_numbered_chapters():
    provider = MwxChapterProvider({
        "parser": "hentai2read", "name": "Hentai2Read", "language": "en",
        "html_hosts": ["hentai2read.com"], "image_hosts": ["static.test"],
        "cover_hosts": ["static.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://hentai2read.com/night_of_asters/1/",
            "title": "1 - Night of Asters",
        },
        {
            "link": "https://hentai2read.com/night_of_asters/prologue/",
            "title": "prologue - Night of Asters Prologue",
        },
    ]})

    assert [(chapter.chapter_number, chapter.volume_number) for chapter in chapters] == [
        ("1", None), ("0", None),
    ]


def test_hentai2read_url_number_wins_over_number_in_subtitle():
    provider = MwxChapterProvider({
        "parser": "hentai2read", "name": "Hentai2Read", "language": "en",
        "html_hosts": ["hentai2read.com"], "image_hosts": ["static.test"],
        "cover_hosts": ["static.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://hentai2read.com/passion_packed/4/",
            "title": "4 - Princess Yoshino: Teacher Chapter 2",
        },
        {
            "link": "https://hentai2read.com/passion_packed/2/",
            "title": "2 - Mako's Doin' Fine 2",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["4", "2"]


def test_weebcentral_source_specific_label_uses_trailing_number():
    chapter = chapter_number({
        "title": "Duel 59",
        "link": "https://weebcentral.com/chapters/example",
    }, parser="weebcentral")
    assert chapter == ("59", None)


def test_unicomics_single_unnumbered_special_is_chapter_one():
    provider = MwxChapterProvider({
        "parser": "unicomics", "name": "UniComics", "language": "ru",
        "html_hosts": ["unicomics.ru"], "image_hosts": ["unicomics.ru"],
        "cover_hosts": ["unicomics.ru"], "enabled": True,
    })

    chapters = provider.chapters_from_metadata({"chapters": [{
        "link": "https://unicomics.ru/comics/online/grimm-fairy-tales-swimsuit-edition",
        "title": "Grimm Fairy Tales: Swimsuit Edition",
    }]})

    assert len(chapters) == 1
    assert chapters[0].chapter_number == "1"


def test_unicomics_orders_multiple_unnumbered_specials():
    provider = MwxChapterProvider({
        "parser": "unicomics", "name": "UniComics", "language": "ru",
        "html_hosts": ["unicomics.ru"], "image_hosts": ["unicomics.ru"],
        "cover_hosts": ["unicomics.ru"], "enabled": True,
    })

    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://unicomics.ru/comics/online/assasin-creed",
            "title": "Assassin's Creed",
        },
        {
            "link": "https://unicomics.ru/comics/online/assasin-creed-artbook",
            "title": "Assassin's Creed. Artbook",
        },
    ]})

    assert [(chapter.chapter_number, chapter.title) for chapter in chapters] == [
        ("1", "Assassin's Creed"),
        ("2", "Assassin's Creed. Artbook"),
    ]


def test_unicomics_lettered_issue_is_a_decimal_supplement():
    provider = MwxChapterProvider({
        "parser": "unicomics", "name": "UniComics", "language": "ru",
        "html_hosts": ["unicomics.ru"], "image_hosts": ["unicomics.ru"],
        "cover_hosts": ["unicomics.ru"], "enabled": True,
    })

    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://unicomics.ru/comics/online/star-wars-mara-jade-6",
            "title": "Star Wars: Mara Jade #6",
        },
        {
            "link": "https://unicomics.ru/comics/online/star-wars-mara-jade-6a",
            "title": "Star Wars: Mara Jade #6A",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["6", "6.1"]


def test_unicomics_epilogue_follows_numbered_issues():
    provider = MwxChapterProvider({
        "parser": "unicomics", "name": "UniComics", "language": "ru",
        "html_hosts": ["unicomics.ru"], "image_hosts": ["unicomics.ru"],
        "cover_hosts": ["unicomics.ru"], "enabled": True,
    })

    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://unicomics.ru/comics/online/world-of-warcraft-ashbringer-3",
            "title": "World of Warcraft: Ashbringer #3",
        },
        {
            "link": "https://unicomics.ru/comics/online/world-of-warcraft-ashbringer-4",
            "title": "World of Warcraft: Ashbringer #4",
        },
        {
            "link": "https://unicomics.ru/comics/online/world-of-warcraft-ashbringer-epilog",
            "title": "World of Warcraft: Ashbringer. Epilogue",
        },
    ]})

    assert [chapter.chapter_number for chapter in chapters] == ["3", "4", "4.1"]


def test_yaoipoisk_blank_label_uses_stable_url_identity():
    assert chapter_number({
        "title": "",
        "link": "https://yaoipoisk.net/manga/example/chapter/1-3",
    }, parser="yaoipoisk") == ("3", "1")


def test_mangahere_requests_pass_the_adult_gate_cookie(monkeypatch):
    captured = {}

    def fake_fetch(client, url, **kwargs):
        captured.update(kwargs)
        return b"<html></html>", url, "text/html"

    monkeypatch.setattr("app.services.chapter_providers.mwx.fetch_public", fake_fetch)
    engine = MwxEngine("mangahere", hosts=frozenset({"www.mangahere.cc"}))
    try:
        engine.fetch("https://www.mangahere.cc/manga/magi/", engine.source.data["manga_complete"])
    finally:
        engine.close()
    assert captured["headers"]["cookie"] == "isAdult=1"


def test_mangahere_reads_every_chapter_list_block():
    source = load_source("mangahere", MANIFEST.parent / "parsers")
    chapter_spec = source.data["manga_complete"]["add_chapter"]
    html = """
        <div id="chapterlist">
          <div id="list-1"><ul class="detail-main-list">
            <li><a href="/manga/work/c999/1.html"><p class="title3">Ch.999</p></a></li>
          </ul><a onclick="javascript:showMore(this);">Expand</a></div>
          <div id="list-2" style="display:none"><ul class="detail-main-list">
            <li><a href="/manga/work/vTBE/c1168/1.html"><p class="title3">Vol.TBE Ch.1168</p></a></li>
            <li><a href="/manga/work/vTBE/c1000/1.html"><p class="title3">Vol.TBE Ch.1000</p></a></li>
          </ul><a onclick="javascript:showMore(this);">Expand</a></div>
        </div>
        <div class="detail-main-list-ad mt15"></div>
    """

    chapters = parse_items(html, chapter_spec, "https://www.mangahere.cc/")

    assert [(chapter["title"], chapter["link"]) for chapter in chapters] == [
        ("Ch.999", "http://m.mangahere.cc/manga/work/c999/1.html"),
        ("Vol.TBE Ch.1168", "http://m.mangahere.cc/manga/work/vTBE/c1168/1.html"),
        ("Vol.TBE Ch.1000", "http://m.mangahere.cc/manga/work/vTBE/c1000/1.html"),
    ]


def test_mangapoisk_reads_embedded_page_json(monkeypatch):
    engine = MwxEngine("mangapoisk", hosts=frozenset({"mangapoisk.dev"}))
    fixture = (
        "&quot;pages&quot;:["
        "{&quot;link&quot;:&quot;https://static2.mangapoisk.dev/pages/1/2/first.jpg&quot;},"
        "{&quot;link&quot;:&quot;https://static3.mangapoisk.dev/pages/1/2/second.jpg?quality=80&amp;v=1&quot;}"
        "]"
    )
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: (fixture, url))
    try:
        pages = engine.chapter("https://mangapoisk.dev/manga/test/chapter/1-1")
    finally:
        engine.close()
    assert pages == [
        "https://static2.mangapoisk.dev/pages/1/2/first.jpg",
        "https://static3.mangapoisk.dev/pages/1/2/second.jpg?quality=80&v=1",
    ]


@pytest.mark.asyncio
async def test_mangapoisk_reads_new_chapter_from_persisted_release(monkeypatch):
    provider = chapter_provider_registry.get("mwx-mangapoisk")
    path = "/manga/remarried-empress-abs3wIE/chapter/1-21"
    saved_url = f"https://mangapoisk.net{path}"
    current_url = f"https://mangapoisk.dev{path}"
    page_url = "https://static2.mangapoisk.dev/pages/1/21/first.jpg"

    def fetch(self, url, section=None):
        assert url == current_url
        return f'<img src="{page_url}">', url

    monkeypatch.setattr(MwxEngine, "fetch", fetch)
    pages = await provider.get_pages(saved_url)
    assert len(pages.pages) == 1
    assert "/api/mwx/images/" in pages.pages[0]
    releases = provider.chapters_from_metadata({
        "chapters": [{"link": current_url, "title": "Том 1 Глава 21"}],
    })
    assert [release.source_id for release in releases] == [saved_url]


def test_mangapoisk_manifest_uses_current_hosts():
    spec = next(spec for spec in json.loads(MANIFEST.read_text("utf-8"))
                if spec["parser"] == "mangapoisk")
    hosts = HostAllowList.from_spec(spec["image_hosts"])

    assert spec["html_hosts"] == ["mangapoisk.dev"]
    assert normalize_public_url("https://static2.mangapoisk.dev/pages/old.jpg", hosts)
    assert normalize_public_url("https://static3.mangapoisk.dev/pages/current.jpg", hosts)
    with pytest.raises(ValueError):
        normalize_public_url("https://static3.mangapoisk.me/pages/legacy.jpg", hosts)


def test_mangapoisk_reads_identity_and_cover_from_embedded_state():
    source = load_source("mangapoisk", MANIFEST.parent / "parsers")
    section = source.data["manga_complete"]
    fixture = (
        "&quot;url&quot;:&quot;/manga/remarried-empress-abs3wIE&quot;,"
        "&quot;link_mini&quot;:&quot;https://static3.mangapoisk.dev/"
        "posters/5123/cover_mini.jpg&quot;"
    )

    assert get_string(fixture, section["uniq"]) == "remarried-empress-abs3wIE"
    assert get_string(fixture, section["cover"]) == (
        "https://static2.mangapoisk.dev/posters/5123/cover_mini.jpg"
    )


@pytest.mark.parametrize(("legacy", "canonical"), [
    (
        "https://mangapoisk.me/manga/work/chapter/1-2?quality=80",
        "https://mangapoisk.dev/manga/work/chapter/1-2?quality=80",
    ),
    (
        "https://static2.mangapoisk.me/pages/1/2/page.jpg",
        "https://static2.mangapoisk.dev/pages/1/2/page.jpg",
    ),
    (
        "https://static3.mangapoisk.me/posters/1/cover.jpg",
        "https://static3.mangapoisk.dev/posters/1/cover.jpg",
    ),
])
def test_mangapoisk_legacy_urls_are_canonicalized(legacy, canonical):
    assert canonical_mwx_url("mangapoisk", legacy) == canonical


def test_mangapoisk_canonicalization_does_not_sanitize_credentials():
    url = "https://attacker@mangapoisk.me/manga/work"
    assert canonical_mwx_url("mangapoisk", url) == url


@pytest.mark.parametrize("old_domain", ["mangapoisk.me", "mangapoisk.net"])
def test_mangapoisk_run_rewrites_a_persisted_legacy_identity(monkeypatch, old_domain):
    spec = next(spec for spec in json.loads(MANIFEST.read_text("utf-8"))
                if spec["parser"] == "mangapoisk")
    provider = MwxChapterProvider(spec)
    calls = []

    class EngineStub:
        def manga(self, url, **kwargs):
            calls.append((url, kwargs))
            return {"link": url}

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(provider, "_engine", lambda **kwargs: EngineStub())

    assert provider._run(
        "manga", f"https://{old_domain}/manga/persisted", include_chapters=False,
    ) == {"link": "https://mangapoisk.net/manga/persisted"}
    assert calls == [
        ("https://mangapoisk.dev/manga/persisted", {"include_chapters": False}),
        "closed",
    ]


def test_mangabuff_reads_pages_when_reader_container_has_attributes(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    fixture = """
      <div class="reader__pages"
           data-reader-progress-url="/reader/progress"
           data-reader-progress-server-time="1794900277750">
        <img src="https://c3.mangabuff.ru/chapters/work/1/42/1.jpeg">
        <img data-src="https://c3.mangabuff.ru/chapters/work/1/42/2.jpeg">
      </div>
      <div class="reader__footer"></div>
    """
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: (fixture, url))
    try:
        pages = engine.chapter("https://mangabuff.ru/manga/work/1/42")
    finally:
        engine.close()

    assert pages == [
        "https://c3.mangabuff.ru/chapters/work/1/42/1.jpeg",
        "https://c3.mangabuff.ru/chapters/work/1/42/2.jpeg",
    ]


def test_mangapoisk_keeps_negative_chapters_and_skips_unnumbered_extras():
    provider = MwxChapterProvider({
        "parser": "mangapoisk", "name": "MangaPoisk", "language": "ru",
        "html_hosts": ["mangapoisk.me"], "image_hosts": ["static2.mangapoisk.me"],
        "cover_hosts": ["static2.mangapoisk.me"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://mangapoisk.me/manga/bleach/chapter/36--97",
            "title": "Том 36 Глава -97 Возвращение к истокам",
        },
        {
            "link": "https://mangapoisk.me/manga/bleach/chapter/58-5205",
            "title": "Том 58 Под знаменем Готея [extra]",
        },
        {
            "link": "https://mangapoisk.me/manga/bleach/chapter/1-1",
            "title": "Том 1 Глава 1",
        },
    ]})
    assert [(chapter.chapter_number, chapter.volume_number) for chapter in chapters] == [
        ("-97", "36"),
        ("1", "1"),
    ]


def test_mangapoisk_recovers_blank_chapter_title_from_stable_url():
    number, volume = chapter_number({
        "link": "https://mangapoisk.me/manga/metropolitan-system/chapter/1-68",
        "title": "",
    }, parser="mangapoisk")
    assert (number, volume) == ("68", "1")


def test_mangapoisk_keeps_first_duplicate_chapter_number():
    provider = MwxChapterProvider({
        "parser": "mangapoisk", "name": "MangaPoisk", "language": "ru",
        "html_hosts": ["mangapoisk.me"], "image_hosts": ["static2.mangapoisk.me"],
        "cover_hosts": ["static2.mangapoisk.me"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://mangapoisk.me/manga/bleach/chapter/47-409",
            "title": "Том 47 Глава 409 Богоубийца 11",
        },
        {
            "link": "https://mangapoisk.me/manga/bleach/chapter/44-409",
            "title": "Том 44 Глава 409 Богоубийца 11",
        },
    ]})
    assert len(chapters) == 1
    assert chapters[0].source_id.endswith("/47-409")


def test_weebcentral_keeps_newer_duplicate_and_complete_numbering():
    provider = MwxChapterProvider({
        "parser": "weebcentral", "name": "Weeb Central", "language": "en",
        "html_hosts": ["weebcentral.com"], "image_hosts": ["temp.compsci88.com"],
        "cover_hosts": ["temp.compsci88.com"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {"link": "https://weebcentral.com/chapters/new-344", "title": "Chapter 344"},
        {"link": "https://weebcentral.com/chapters/619", "title": "Chapter 619"},
        {"link": "https://weebcentral.com/chapters/old-344", "title": "Chapter 344"},
        {"link": "https://weebcentral.com/chapters/1", "title": "Chapter 1"},
    ]})
    assert [chapter.chapter_number for chapter in chapters] == ["344", "619", "1"]
    assert chapters[0].source_id.endswith("/new-344")


@pytest.mark.parametrize("rows,expected", [
    ([
        ("chapter-38-eng-li", "Chapters 38 eng li"),
        ("chapter-38-fixed-eng-li", "Chapters 38 fixed eng li"),
    ], "chapter-38-fixed-eng-li"),
    ([
        ("chapter-333-fix-eng-li", "Chapters 333.fix eng li"),
        ("chapter-333-eng-li", "Chapters 333 eng li"),
    ], "chapter-333-fix-eng-li"),
])
def test_mangarawclub_prefers_corrected_duplicate_in_any_order(rows, expected):
    provider = MwxChapterProvider({
        "parser": "mangarawclub", "name": "Manga Geko", "language": "en",
        "html_hosts": ["www.mgeko.cc"], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {"link": f"https://www.mgeko.cc/reader/en/{slug}/", "title": title}
        for slug, title in rows
    ]})
    assert len(chapters) == 1
    assert chapters[0].source_id.endswith(f"/{expected}/")


def test_mangarawclub_keeps_newest_unmarked_duplicate():
    provider = MwxChapterProvider({
        "parser": "mangarawclub", "name": "Manga Geko", "language": "en",
        "html_hosts": ["www.mgeko.cc"], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://www.mgeko.cc/reader/en/dr-frost-chapter-202-eng-li/",
            "title": "Chapters 202 eng li",
        },
        {
            "link": "https://www.mgeko.cc/reader/en/dr-frost-chapter-202-en-eng-li/",
            "title": "Chapters 202.EN eng li",
        },
    ]})

    assert len(chapters) == 1
    assert chapters[0].source_id.endswith("/dr-frost-chapter-202-eng-li/")


def test_unknown_number_and_duplicate_numbers_fail_closed():
    with pytest.raises(ParserError):
        chapter_number({"title": "Extra", "link": "https://example.org/opaque"})
    provider = MwxChapterProvider(SPEC)
    with pytest.raises(ParserError):
        provider.chapters_from_metadata({"chapters": [
            {"title": "Глава 1", "link": "https://read.yagami.me/one"},
            {"title": "Глава 1", "link": "https://read.yagami.me/two"},
        ]})


@pytest.mark.parametrize(("path", "title", "expected"), [
    ("14/96/", "Сцена 96: Путешествие. Конец.", ("96", "14")),
    ("14/94/2/", "Сцена 94.2: Руки (Часть 2)", ("94.2", "14")),
    ("14/0/", "Дополнительная сцена. Летние цвета Эдема", ("0", "14")),
])
def test_yagami_reader_url_defines_chapter_identity(path, title, expected):
    assert chapter_number({
        "title": title,
        "link": f"https://read.yagami.me/read/neon_genesis_evangelion/{path}",
    }, parser="yagami") == expected


@pytest.mark.parametrize("parser,marker", [
    ("hentai2read", "No chapters found for this manga!"),
    ("hentai2read", "This manga has been licensed thus it's not available for reading."),
    ("mangabuff", ">Нет глав</button>"),
    ("mangahere", "No Chapters."),
    ("mangatown", "No Manga Chapter"),
    ("mangatown", "The series One Piece has been licensed, it is not available in MangaTown."),
    ("weebcentral", "This series is currently unavailable"),
])
def test_source_declared_empty_chapter_list_is_not_a_parser_failure(monkeypatch, parser, marker):
    from app.vendor.mwx.engine import Engine

    engine = MwxEngine(parser, hosts=frozenset({"example.test"}))
    engine.title_html = f"<div>{marker}</div>"

    def manga(_engine, _url, *, include_chapters=True):
        if include_chapters:
            raise ParserError(f"{parser}: главы не найдены; возможно, источник требует адаптер")
        return {"title": "Empty title"}

    monkeypatch.setattr(Engine, "manga", manga)
    try:
        assert engine.manga("https://example.test/manga/empty/")["chapters"] == []
    finally:
        engine.close()


def test_hentai2read_title_page_is_kept_for_empty_chapter_detection():
    engine = MwxEngine("hentai2read", hosts=frozenset({"hentai2read.com"}))
    try:
        engine._keep_page(
            "<p>No chapters found for this manga!</p>",
            "https://hentai2read.com/god_bless_you/",
        )
        assert "No chapters found" in engine.title_html
    finally:
        engine.close()


def test_unicomics_uses_available_series_cards_when_first_issue_is_gone(monkeypatch):
    from app.vendor.mwx.engine import Engine

    engine = MwxEngine("unicomics", hosts=frozenset({"unicomics.ru"}))
    engine.title_html = """
        <div class="comic-card">
          <div class="comic-title-ru">Нелюдь №1</div>
          <div class="comic-title-en">Inhuman #1</div>
        </div>
        <div class="comic-card">
          <div class="comic-title-ru">Нелюдь №2</div>
          <div class="comic-title-en">Inhuman #2</div>
          <a href="https://unicomics.ru/comics/online/inhuman-02"
             class="btn-common-grid">Читать онлайн</a>
        </div>
    """

    def manga(_engine, _url, *, include_chapters=True):
        if include_chapters:
            request = httpx.Request("GET", "https://unicomics.ru/comics/online/inhuman-01")
            response = httpx.Response(404, request=request)
            raise httpx.HTTPStatusError("missing issue", request=request, response=response)
        return {"title": "Нелюдь"}

    monkeypatch.setattr(Engine, "manga", manga)
    try:
        result = engine.manga("https://unicomics.ru/comics/series/inhuman")
        assert result["chapters"] == [{
            "link": "https://unicomics.ru/comics/online/inhuman-02",
            "title": "Нелюдь №2 | Inhuman #2",
            "uniq": "inhuman-02",
        }]
    finally:
        engine.close()


def test_mangatown_title_redirect_to_search_is_a_mapping_failure(monkeypatch):
    host = "www.mangatown.com"
    title_url = f"https://{host}/manga/stale/"
    search_url = f"https://{host}/search?stype=1&name=stale"

    def respond(request):
        if request.url.path == "/manga/stale/":
            return httpx.Response(302, headers={"Location": search_url})
        assert str(request.url) == search_url
        return httpx.Response(200, text="<html><title>Search Results</title></html>")

    monkeypatch.setattr("app.services.mwx_transport.check_public_dns", lambda url: None)
    engine = MwxEngine("mangatown", hosts=frozenset({host}))
    engine.client.close()
    engine.client = httpx.Client(transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(SourceTitleRedirectedToSearch) as failed:
            engine.manga(title_url)
        verdict = classify(failed.value)
        assert verdict is SourceFailure.MISSING
        assert not blames_the_source(verdict)
        assert "Search Results" in engine.fetch(search_url)[0]
    finally:
        engine.close()


@pytest.mark.parametrize("parser", ["hentai2read", "mangahere", "mangakatana", "mangatown"])
def test_temporary_200_page_without_chapters_is_retryable(monkeypatch, parser):
    from app.vendor.mwx.engine import Engine

    engine = MwxEngine(parser, hosts=frozenset({"example.test"}))
    engine.title_html = "<html><title>Please wait</title></html>"

    def manga(_engine, _url, *, include_chapters=True):
        raise ParserError(f"{parser}: главы не найдены; возможно, источник требует адаптер")

    monkeypatch.setattr(Engine, "manga", manga)
    try:
        with pytest.raises(UnexpectedSourcePageError):
            engine.manga("https://example.test/manga/temporary/")
    finally:
        engine.close()


def test_yaoipoisk_empty_chapter_endpoint_is_not_a_parser_failure(monkeypatch):
    from app.vendor.mwx.engine import Engine

    engine = MwxEngine("yaoipoisk", hosts=frozenset({"example.test"}))
    engine.chapter_list_html = """
        <p class="infinite-scroll-error">Больше страниц нет</p>
        <div class="chapters-infinite-pagination"></div>
    """

    def manga(_engine, _url, *, include_chapters=True):
        if include_chapters:
            raise ParserError("yaoipoisk: главы не найдены; возможно, источник требует адаптер")
        return {"title": "Empty title"}

    monkeypatch.setattr(Engine, "manga", manga)
    try:
        assert engine.manga("https://example.test/manga/empty/")["chapters"] == []
    finally:
        engine.close()


def test_mangarawclub_empty_all_chapters_page_is_not_a_parser_failure(monkeypatch):
    from app.vendor.mwx.engine import Engine

    engine = MwxEngine("mangarawclub", hosts=frozenset({"example.test"}))
    engine.chapter_list_html = '<ul class="chapter-list"></ul>'

    def manga(_engine, _url, *, include_chapters=True):
        if include_chapters:
            raise ParserError("mangarawclub: главы не найдены; возможно, источник требует адаптер")
        return {"title": "Empty title"}

    monkeypatch.setattr(Engine, "manga", manga)
    try:
        assert engine.manga("https://example.test/manga/empty/")["chapters"] == []
    finally:
        engine.close()


MANGABUFF_SPEC = {
    "parser": "mangabuff", "name": "MangaBuff", "language": "ru",
    "html_hosts": ["mangabuff.ru"], "image_hosts": ["mangabuff.ru"],
    "cover_hosts": ["mangabuff.ru"], "enabled": True,
}


class _MangaBuffSite:
    """The smallest MangaBuff that can be signed in to and signed out of.

    It counts sign-ins, because the count is the whole defect: the provider
    builds a new engine per operation, and each one used to buy its own.
    """

    CHAPTERS = ('<div class="reader-chapters">'
                '<a href="https://mangabuff.ru/manga/x/1/1">1</a></div>')
    ANONYMOUS = "<div>Войдите, чтобы читать</div>"
    COOKIE = "mangabuff_session=abc"

    def __init__(self):
        self.lock = threading.Lock()
        self.logins = 0
        self.pages = 0
        # Flipped by a test to act out an identity the site has forgotten
        # while our process still holds its cookie.
        self.session_valid = True
        self.refuse = False

    def handle(self, request):
        if request.url.path == "/login":
            if request.method == "GET":
                return httpx.Response(
                    200, text='<meta name="csrf-token" content="t">'
                )
            with self.lock:
                self.logins += 1
                if self.refuse:
                    return httpx.Response(200, json={"status": False})
                self.session_valid = True
            return httpx.Response(
                200, json={"status": True},
                headers={"set-cookie": f"{self.COOKIE}; Path=/"},
            )
        with self.lock:
            self.pages += 1
            valid = self.session_valid
        if not valid or self.COOKIE not in request.headers.get("cookie", ""):
            return httpx.Response(200, text=self.ANONYMOUS)
        return httpx.Response(200, text=self.CHAPTERS)


def _install_mangabuff(monkeypatch):
    """Serve the site over MockTransport and give the engine a credential."""
    site = _MangaBuffSite()
    monkeypatch.setattr(
        httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(site.handle)
    )

    def fetch(client, url, *, hosts=None, headers=None, image=False,
              visited=None, deadline=None):
        # Stands in for fetch_public, whose DNS check no fixture host survives.
        # It goes through the same client, so the cookie is really exercised.
        response = client.get(url, headers=headers or {})
        return response.content, str(response.url), "text/html"

    monkeypatch.setattr(mwx_module, "fetch_public", fetch)

    real = mwx_module.get_settings()

    class _WithCredential:
        MANGABUFF_LOGIN = "reader@example.test"
        MANGABUFF_PASSWORD = "secret"

        def __getattr__(self, name):
            return getattr(real, name)

    monkeypatch.setattr(mwx_module, "get_settings", _WithCredential)
    return site


def _chapter_page(session, url):
    """One operation's worth of engine: built, used, thrown away."""
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}), session=session)
    try:
        return engine.fetch(url)[0]
    finally:
        engine.close()


def test_mangabuff_signs_in_once_across_many_operations(monkeypatch):
    """The defect itself: one identity per source, not one per operation.

    Every metadata refresh and every chapter a reader opens builds a fresh
    engine, and each used to POST /login. At the sweep's budget of thirty
    mappings a pass that is over two thousand sign-ins a day from one address
    with one account, plus one per chapter read.
    """
    site = _install_mangabuff(monkeypatch)
    provider = MwxChapterProvider(MANGABUFF_SPEC)

    for n in range(5):
        page = _chapter_page(provider.session, f"https://mangabuff.ru/manga/t{n}/1/1")
        assert "reader-chapters" in page

    assert site.logins == 1
    assert site.pages == 5


@pytest.mark.asyncio
async def test_the_provider_gives_every_engine_the_same_identity(monkeypatch):
    """The wiring, not just the mechanism: four construction sites, one session.

    _run builds a fresh engine per operation and closes it in `finally`, so
    an engine that owns its own identity throws it away every time. This is
    the test that fails if any of those sites stops passing the session.
    """
    from app.vendor.mwx.engine import Engine

    site = _install_mangabuff(monkeypatch)
    provider = MwxChapterProvider(MANGABUFF_SPEC)

    def manga(self, url, *, include_chapters=True):
        # Stands in for the recipe walk. What matters is that the walk ends
        # on a chapter route, which is where mangabuff wants a signed-in
        # reader -- the "Читать" link on the title page is one.
        self.fetch(url.rstrip("/") + "/1/1")
        return {"link": url, "title": "t", "chapters": []}

    monkeypatch.setattr(Engine, "manga", manga)

    for n in range(4):
        await provider.get_metadata(f"https://mangabuff.ru/manga/t{n}")

    assert site.logins == 1
    assert site.pages == 4


def test_a_later_engine_carries_the_session_cookie(monkeypatch):
    """The cookies move, and they move as copies.

    A shared live jar would be the obvious implementation and is the one that
    breaks: http.cookiejar walks its dict without its own lock while another
    thread's response inserts into it.
    """
    site = _install_mangabuff(monkeypatch)
    provider = MwxChapterProvider(MANGABUFF_SPEC)
    _chapter_page(provider.session, "https://mangabuff.ru/manga/a/1/1")

    later = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}),
                      session=provider.session)
    try:
        assert later._generation == 1
        # Already believes itself signed in, which is what stops it asking.
        assert later._mangabuff_authenticated is True
        assert "reader-chapters" in later.fetch("https://mangabuff.ru/manga/b/1/1")[0]
    finally:
        later.close()

    assert site.logins == 1
    names = {cookie.name for cookie in provider.session._cookies}
    assert names == {"mangabuff_session"}


def test_an_expired_session_is_renewed_instead_of_parking_the_title(monkeypatch):
    """A page without the chapter block is what raises "главы не найдены".

    That verdict is terminal in chapter_refresh: the mapping is parked and a
    person gets a bug report per title. An expired cookie is not a bug, so it
    has to be answered before the parser ever sees the page.
    """
    site = _install_mangabuff(monkeypatch)
    # Otherwise the floor that protects a genuinely chapterless title from
    # buying a sign-in every refresh suppresses the renewal under test.
    monkeypatch.setattr(mwx_module, "SESSION_TRUST_SECONDS", 0)
    provider = MwxChapterProvider(MANGABUFF_SPEC)

    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}),
                       session=provider.session)
    try:
        engine.fetch("https://mangabuff.ru/manga/a/1/1")
        site.session_valid = False
        page = engine.fetch("https://mangabuff.ru/manga/a/1/1")[0]
    finally:
        engine.close()

    assert "reader-chapters" in page
    assert site.logins == 2
    # Once, not until it works: a site that answers this way twice is not one
    # we are merely signed out of.
    assert site.pages == 3


def test_two_threads_sign_in_once(monkeypatch):
    """A lock alone only serialises the stampede; the generation collapses it.

    When an identity goes stale every operation in flight discovers it at the
    same moment, and each would take the lock in turn and sign in again.
    """
    site = _install_mangabuff(monkeypatch)
    provider = MwxChapterProvider(MANGABUFF_SPEC)
    ready = threading.Barrier(2)
    pages: list[str] = []

    def work(n):
        engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}),
                           session=provider.session)
        try:
            # Both adopt before either signs in, which is the race.
            ready.wait(5)
            pages.append(engine.fetch(f"https://mangabuff.ru/manga/t{n}/1/1")[0])
        finally:
            engine.close()

    threads = [threading.Thread(target=work, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()

    assert site.logins == 1
    assert [page for page in pages if "reader-chapters" in page] == pages
    assert len(pages) == 2


def test_a_refused_sign_in_is_not_retried_for_an_hour(monkeypatch):
    """A rotated password is the case that actually gets the account banned.

    Without the cooldown the next mapping retries it immediately, thirty times
    a pass, which is indistinguishable from credential stuffing.
    """
    site = _install_mangabuff(monkeypatch)
    site.refuse = True
    provider = MwxChapterProvider(MANGABUFF_SPEC)

    with pytest.raises(SourceLoginRefused):
        _chapter_page(provider.session, "https://mangabuff.ru/manga/a/1/1")
    with pytest.raises(SourceLoginRefused):
        _chapter_page(provider.session, "https://mangabuff.ru/manga/b/1/1")

    assert site.logins == 1


def test_a_refusal_carries_no_response_body(monkeypatch):
    """_stop_source writes str(exc) into a column and into Telegram.

    This exception no longer reaches that path, but a cookie put in the
    message would only have to be forwarded once.
    """
    site = _install_mangabuff(monkeypatch)
    site.refuse = True
    provider = MwxChapterProvider(MANGABUFF_SPEC)

    with pytest.raises(SourceLoginRefused) as caught:
        _chapter_page(provider.session, "https://mangabuff.ru/manga/a/1/1")

    # Not a ParserError, which chapter_refresh reads as terminal.
    assert not isinstance(caught.value, ParserError)
    assert _MangaBuffSite.COOKIE not in str(caught.value)
    assert "secret" not in str(caught.value)


def test_mangabuff_authenticates_lazily_for_chapter_routes(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    engine.client = MagicMock()
    engine.client.get.return_value = httpx.Response(
        200,
        text='<meta name="csrf-token" content="csrf-value">',
        request=httpx.Request("GET", "https://mangabuff.ru/login"),
    )
    engine.client.post.return_value = httpx.Response(
        200,
        json={"status": True},
        request=httpx.Request("POST", "https://mangabuff.ru/login"),
    )
    monkeypatch.setattr(
        "app.services.chapter_providers.mwx.get_settings",
        lambda: SimpleNamespace(MANGABUFF_LOGIN="reader@example.test", MANGABUFF_PASSWORD="secret"),
    )

    engine._authenticate_mangabuff()
    engine._authenticate_mangabuff()

    engine.client.get.assert_called_once_with("https://mangabuff.ru/login")
    engine.client.post.assert_called_once()
    assert engine.client.post.call_args.kwargs["data"]["email"] == "reader@example.test"


def test_mangabuff_accepts_login_redirect_for_an_authenticated_session(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    engine.client = MagicMock()
    engine.client.get.return_value = httpx.Response(
        302,
        headers={"location": "https://mangabuff.ru"},
        request=httpx.Request("GET", "https://mangabuff.ru/login"),
    )
    monkeypatch.setattr(
        "app.services.chapter_providers.mwx.get_settings",
        lambda: SimpleNamespace(MANGABUFF_LOGIN="reader@example.test", MANGABUFF_PASSWORD="secret"),
    )

    engine._authenticate_mangabuff()

    engine.client.post.assert_not_called()
    assert engine._mangabuff_authenticated is True


def test_mangabuff_rejects_login_redirect_to_an_unexpected_destination(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    engine.client = MagicMock()
    engine.client.get.return_value = httpx.Response(
        302,
        headers={"location": "https://example.test/login"},
        request=httpx.Request("GET", "https://mangabuff.ru/login"),
    )
    monkeypatch.setattr(
        "app.services.chapter_providers.mwx.get_settings",
        lambda: SimpleNamespace(MANGABUFF_LOGIN="reader@example.test", MANGABUFF_PASSWORD="secret"),
    )

    with pytest.raises(httpx.HTTPStatusError):
        engine._authenticate_mangabuff()

    engine.client.post.assert_not_called()


def test_yaoipoisk_reversed_chapter_identifier_is_recovered():
    provider = MwxChapterProvider({
        "parser": "yaoipoisk", "name": "YaoiPoisk", "language": "ru",
        "html_hosts": ["yaoipoisk.net"], "image_hosts": ["static2.yaoipoisk.net"],
        "cover_hosts": ["static2.yaoipoisk.net"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [{
        "link": "https://yaoipoisk.net/manga/honey-bear/chapter/45-4",
        "title": "Том 45 Глава 4",
    }]})
    assert chapters[0].chapter_number == "45"
    assert chapters[0].volume_number is None

    chapters = provider.chapters_from_metadata({"chapters": [
        {"link": "https://yaoipoisk.net/manga/honey-bear/chapter/2-45", "title": "Том 2 Глава 45"},
        {"link": "https://yaoipoisk.net/manga/honey-bear/chapter/45-4", "title": "Том 45 Глава 4"},
    ]})
    assert [(chapter.chapter_number, chapter.volume_number) for chapter in chapters] == [("45", "2")]


def test_yaoipoisk_skips_unnumbered_extra_entries():
    provider = MwxChapterProvider({
        "parser": "yaoipoisk", "name": "YaoiPoisk", "language": "ru",
        "html_hosts": ["yaoipoisk.net"], "image_hosts": ["static2.yaoipoisk.net"],
        "cover_hosts": ["static2.yaoipoisk.net"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {
            "link": "https://yaoipoisk.net/manga/risouteki-renai-no-jouken/chapter/1-extra",
            "title": 'Том 1 Из тви автора "Отчёт о записи CD-драмы" [extra]',
        },
        {
            "link": "https://yaoipoisk.net/manga/risouteki-renai-no-jouken/chapter/1-1",
            "title": "Том 1 Глава 1",
        },
    ]})
    assert [(chapter.chapter_number, chapter.volume_number) for chapter in chapters] == [("1", "1")]


@pytest.mark.parametrize("parser,host", [
    ("mangabuff", "mangabuff.ru"),
    ("mangahere", "www.mangahere.cc"),
    ("mangakatana", "mangakatana.com"),
    ("mangatown", "www.mangatown.com"),
    ("yaoipoisk", "yaoipoisk.net"),
])
def test_volume_local_chapter_numbers_become_global_sequence(parser, host):
    provider = MwxChapterProvider({
        "parser": parser, "name": parser, "language": "en",
        "html_hosts": [host], "image_hosts": ["images.test"],
        "cover_hosts": ["images.test"], "enabled": True,
    })
    chapters = provider.chapters_from_metadata({"chapters": [
        {"link": f"https://{host}/manga/work/v02/c002/", "title": "Vol.02 Ch.002"},
        {"link": f"https://{host}/manga/work/v02/c001/", "title": "Vol.02 Ch.001"},
        {"link": f"https://{host}/manga/work/v01/c002/", "title": "Vol.01 Ch.002"},
        {"link": f"https://{host}/manga/work/v01/c001/", "title": "Vol.01 Ch.001"},
    ]})
    assert [(chapter.chapter_number, chapter.volume_number) for chapter in chapters] == [
        ("1", "01"), ("2", "01"), ("3", "02"), ("4", "02"),
    ]


def test_duplicate_matching_includes_mangadex_style_alternative_titles():
    title = SimpleNamespace(
        title="Primary",
        localized_titles={"ru": "Основное"},
        alt_titles=[{"en": "Honey Bear"}, {"ko": "허니 베어"}],
    )
    assert "honeybear" in title_names(title)


@pytest.mark.parametrize("url", ["https://localhost/", "https://read.yagami.me.evil.test/a",
    "file:///etc/passwd", "https://u:p@read.yagami.me/", "https://read.yagami.me:8080/",
    "https://read.yagami.me\\@localhost/", "https://read.yagami.me/\n"])
def test_hosts_are_exact_and_urls_restricted(url):
    with pytest.raises(ValueError):
        normalize_public_url(url, frozenset(SPEC["html_hosts"]))


def test_legacy_http_is_upgraded():
    assert normalize_public_url("http://read.yagami.me/a", frozenset(SPEC["html_hosts"])) == "https://read.yagami.me/a"


def png():
    out = BytesIO()
    Image.new("RGB", (2, 3)).save(out, format="PNG")
    return out.getvalue()


async def served_image(url, chapter):
    """A stand-in for the providers' now-async fetch_image."""
    return png(), url, "image/png"


async def _no_dns_check(url):
    """monkeypatch replacement for check_public_dns_async."""


def test_octet_stream_is_validated_and_gets_real_mime(monkeypatch):
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns", lambda url: None)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200,
        headers={"content-type": "application/octet-stream"}, content=png()))) as client:
        data, url, mime = fetch_public(client, "https://read.yagami.me/a", hosts=frozenset(SPEC["image_hosts"]), headers={}, image=True)
    assert mime == "image/png"
    assert data == png()


def test_redirect_to_other_host_is_never_requested(monkeypatch):
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns", lambda url: None)
    calls = []
    def upstream(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
    with httpx.Client(transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(ValueError):
            fetch_public(client, "https://read.yagami.me/a", hosts=frozenset(SPEC["image_hosts"]), headers={})
    assert calls == ["https://read.yagami.me/a"]


def test_private_dns_is_rejected(monkeypatch):
    from app.services.mwx_transport import check_public_dns
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError):
        check_public_dns("https://read.yagami.me/a")


# The async twins below exist because the image path no longer runs the code
# above. An async fetcher whose SSRF guards are only tested on the sync side is
# exactly how the two implementations drift into a hole.


@pytest.mark.asyncio
async def test_async_octet_stream_is_validated_and_gets_real_mime(monkeypatch):
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns_async", _no_dns_check)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200,
        headers={"content-type": "application/octet-stream"}, content=png()))) as client:
        data, url, mime = await fetch_public_async(client, "https://read.yagami.me/a",
            hosts=frozenset(SPEC["image_hosts"]), headers={}, image=True)
    assert mime == "image/png"
    assert data == png()


@pytest.mark.asyncio
async def test_async_redirect_to_other_host_is_never_requested(monkeypatch):
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns_async", _no_dns_check)
    calls = []
    def upstream(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(ValueError):
            await fetch_public_async(client, "https://read.yagami.me/a",
                                     hosts=frozenset(SPEC["image_hosts"]), headers={})
    assert calls == ["https://read.yagami.me/a"]


@pytest.mark.asyncio
async def test_async_private_dns_is_rejected(monkeypatch):
    from app.services.mwx_transport import check_public_dns_async
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError):
        await check_public_dns_async("https://read.yagami.me/a")


@pytest.mark.asyncio
async def test_async_oversized_body_is_refused_while_streaming(monkeypatch):
    """The cap is enforced as bytes arrive, not after the body is in memory."""
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns_async", _no_dns_check)
    monkeypatch.setattr("app.services.mwx_transport.MAX_IMAGE_BYTES", 64)
    transport = httpx.MockTransport(lambda r: httpx.Response(
        200, headers={"content-type": "image/png"}, content=png() * 20))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(ValueError):
            await fetch_public_async(client, "https://read.yagami.me/a.png",
                                     hosts=frozenset(SPEC["image_hosts"]), headers={}, image=True)


def test_parser_credentials_are_never_sent():
    headers = source_headers({"host": "https://source.test"}, {"headers": {
        "Cookie": "private", "Authorization": "Bearer private", "X-Api-Key": "private",
        "Referer": "%%url%%", "Site-Id": "1", "User-Agent": "MangaWatcherX",
    }})
    assert "cookie" not in headers and "authorization" not in headers and "x-api-key" not in headers
    assert headers["referer"] == "https://source.test"


def test_unicode_escapes_are_decoded_without_mojibake():
    assert apply_replace(r"\u041c\u0430\u0434\u0430\u0440\u0430", {"clear_escape": True}) == "Мадара"


@pytest.mark.parametrize(("raw", "expected"), [
    ("10.09.2026", datetime(2026, 9, 10, tzinfo=timezone.utc)),
    ("Jan 09,2025", datetime(2025, 1, 9, tzinfo=timezone.utc)),
    ("Mar-06-2022", datetime(2022, 3, 6, tzinfo=timezone.utc)),
    ("March 20, 2022, 2:21 a.m.", datetime(2022, 3, 20, 2, 21,
                                           tzinfo=timezone.utc)),
    ("Nov. 28, 2021, 5:57 a.m.", datetime(2021, 11, 28, 5, 57,
                                          tzinfo=timezone.utc)),
    ("Feb. 20, 2022, noon", datetime(2022, 2, 20, 12, 0,
                                     tzinfo=timezone.utc)),
    ("18 января 2026", datetime(2026, 1, 18, tzinfo=timezone.utc)),
    ("2026-09-29 19:46:35.663", datetime(2026, 9, 29, 19, 46, 35, 663000,
                                        tzinfo=timezone.utc)),
    ("2024-09-07T17:04:15.717Z", datetime(2024, 9, 7, 17, 4, 15, 717000,
                                          tzinfo=timezone.utc)),
    ("2 дня назад", datetime(2026, 10, 3, 12, 30, tzinfo=timezone.utc)),
    ("about 6years ago", datetime(2020, 10, 5, 12, 30, tzinfo=timezone.utc)),
    ("4 years, 6 months", datetime(2022, 4, 5, 12, 30, tzinfo=timezone.utc)),
    ("an hour ago", datetime(2026, 10, 5, 11, 30, tzinfo=timezone.utc)),
    ("1 месяц назад", datetime(2026, 9, 5, 12, 30, tzinfo=timezone.utc)),
    ("not a date", None),
])
def test_mwx_publication_dates(raw, expected):
    now = datetime(2026, 10, 5, 12, 30, tzinfo=timezone.utc)
    assert mwx_published_at(raw, now=now) == expected


def test_parser_recipe_emits_chapter_publication_date():
    rows = parse_items(
        '<li><a href="/chapter/1">Chapter 1</a><time datetime="2026-09-29">today</time></li>',
        {
            "next": "<li>",
            "link": {"token1": "href=\"", "token2": "\""},
            "title": {"token1": ">", "token2": "</a>"},
            "published_at": {"token1": "datetime=\"", "token2": "\""},
        },
        "https://example.test/title",
    )
    assert rows == [{
        "link": "https://example.test/chapter/1",
        "title": "Chapter 1",
        "uniq": "1",
        "published_at": "2026-09-29",
    }]


def test_mangabuff_lazy_chapters_are_joined_before_recipe_parsing(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    page = """
      <meta name="csrf-token" content="token">
      <div class="manga" data-id="61"></div>
      <div class="load-chapters-trigger"></div>
      <div class="chapters__list">
        <a href="https://mangabuff.ru/manga/work/1/2" class="chapters__item"
           data-chapter-date="10.09.2026"><div class="chapters__add-date">10.09.2026</div></a>
      </div>
      <div class="col l3 l12">
    """
    response = MagicMock()
    response.json.return_value = {"content": r"""
      <a href=\"https://mangabuff.ru/manga/work/1/1\" class=\"chapters__item\"
         data-chapter-date=\"05.09.2026\"><div class=\"chapters__add-date\">05.09.2026</div></a>
    """}
    monkeypatch.setattr(engine.client, "post", MagicMock(return_value=response))
    try:
        expanded = engine._expand_mangabuff_chapters(
            page, "https://mangabuff.ru/manga/work",
        )
        spec = engine.source.data["manga_complete"]["add_chapter"]
        chapters = parse_items(expanded, spec, "https://mangabuff.ru/manga/work")
    finally:
        engine.close()

    assert [(item["link"], item["published_at"]) for item in chapters] == [
        ("https://mangabuff.ru/manga/work/1/2", "10.09.2026"),
        ("https://mangabuff.ru/manga/work/1/1", "05.09.2026"),
    ]
    assert engine._mangabuff_publication_dates == {
        "https://mangabuff.ru/manga/work/1/2": "10.09.2026",
        "https://mangabuff.ru/manga/work/1/1": "05.09.2026",
    }
    response.raise_for_status.assert_called_once_with()


def test_mangabuff_lazy_chapters_refresh_stale_csrf_once(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    stale_page = """
      <meta name="csrf-token" content="stale-token">
      <div class="manga" data-id="61"></div>
      <div class="load-chapters-trigger"></div>
      <div class="chapters__list"></div>
      <div class="col l3 l12">
    """
    fresh_page = stale_page.replace("stale-token", "fresh-token")
    rejected = MagicMock(status_code=419)
    accepted = MagicMock(status_code=200)
    accepted.json.return_value = {"content": r"""
      <a href=\"https://mangabuff.ru/manga/work/1/1\" class=\"chapters__item\"
         data-chapter-date=\"05.09.2026\"><div class=\"chapters__add-date\">05.09.2026</div></a>
    """}
    post = MagicMock(side_effect=[rejected, accepted])
    renew = MagicMock()
    refresh = MagicMock(return_value=(
        fresh_page, "https://mangabuff.ru/manga/work",
    ))
    monkeypatch.setattr(engine.client, "post", post)
    monkeypatch.setattr(engine, "_authenticate_mangabuff", renew)
    monkeypatch.setattr(engine, "_fetch_once", refresh)
    try:
        expanded = engine._expand_mangabuff_chapters(
            stale_page, "https://mangabuff.ru/manga/work",
        )
    finally:
        engine.close()

    assert "https://mangabuff.ru/manga/work/1/1" in expanded
    renew.assert_called_once_with(renew=True)
    refresh.assert_called_once_with(
        "https://mangabuff.ru/manga/work", "manga_complete",
    )
    assert post.call_count == 2
    assert post.call_args_list[0].kwargs["headers"]["X-CSRF-TOKEN"] == "stale-token"
    assert post.call_args_list[1].kwargs["headers"]["X-CSRF-TOKEN"] == "fresh-token"
    accepted.raise_for_status.assert_called_once_with()


def test_maintenance_200_response_is_a_source_outage(monkeypatch):
    engine = MwxEngine("mangakatana", hosts=frozenset({"mangakatana.com"}))
    monkeypatch.setattr(
        engine,
        "_fetch_once",
        lambda _url, _section=None: (
            "maintenance",
            "https://mangakatana.com/manga/a.1",
        ),
    )
    try:
        with pytest.raises(UnexpectedSourcePageError) as caught:
            engine.fetch(
                "https://mangakatana.com/manga/a.1",
                "manga_complete",
            )
    finally:
        engine.close()

    assert classify(caught.value) is SourceFailure.UNAVAILABLE


def test_mangarawclub_cloudflare_403_is_a_source_outage(monkeypatch):
    engine = MwxEngine("mangarawclub", hosts=frozenset({"www.mgeko.cc"}))
    request = httpx.Request("GET", "https://www.mgeko.cc/manga/a/")
    response = httpx.Response(
        403,
        headers={"server": "cloudflare", "cf-ray": "edge-request"},
        request=request,
    )

    def refused(*_args, **_kwargs):
        raise httpx.HTTPStatusError(
            "forbidden", request=request, response=response,
        )

    monkeypatch.setattr(
        "app.services.chapter_providers.mwx.fetch_public", refused,
    )
    try:
        with pytest.raises(UnexpectedSourcePageError) as caught:
            engine._fetch_once(request.url, engine.source.data["manga_complete"])
    finally:
        engine.close()

    assert classify(caught.value) is SourceFailure.UNAVAILABLE


def test_mangarawclub_origin_403_remains_mapping_failure(monkeypatch):
    engine = MwxEngine("mangarawclub", hosts=frozenset({"www.mgeko.cc"}))
    request = httpx.Request("GET", "https://www.mgeko.cc/manga/a/")
    response = httpx.Response(403, headers={"server": "nginx"}, request=request)

    def refused(*_args, **_kwargs):
        raise httpx.HTTPStatusError(
            "forbidden", request=request, response=response,
        )

    monkeypatch.setattr(
        "app.services.chapter_providers.mwx.fetch_public", refused,
    )
    try:
        with pytest.raises(httpx.HTTPStatusError):
            engine._fetch_once(request.url, engine.source.data["manga_complete"])
    finally:
        engine.close()


def test_mangabuff_short_list_collects_dates_without_lazy_request(monkeypatch):
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    page = """
      <div class="manga" data-id="62"></div>
      <div class="chapters__list">
        <a href="https://mangabuff.ru/manga/short/1/1" class="chapters__item"
           data-chapter-date="04.10.2026"><div class="chapters__add-date">04.10.2026</div></a>
      </div>
      <div class="col l3 l12">
    """
    post = MagicMock()
    monkeypatch.setattr(engine.client, "post", post)
    try:
        engine._expand_mangabuff_chapters(page, "https://mangabuff.ru/manga/short")
    finally:
        engine.close()

    assert engine._mangabuff_publication_dates == {
        "https://mangabuff.ru/manga/short/1/1": "04.10.2026",
    }
    post.assert_not_called()


def test_mangabuff_reads_chapters_from_the_expanded_title_page(monkeypatch):
    """The reader route no longer carries the title's complete chapter list."""
    engine = MwxEngine("mangabuff", hosts=frozenset({"mangabuff.ru"}))
    title_url = "https://mangabuff.ru/manga/work"
    page = """
      <title>Work</title>
      <meta property="og:url" content="https://mangabuff.ru/manga/work">
      <a href="https://mangabuff.ru/manga/work/1/2">Читать</a>
      <div class="reader-chapters">
        <a href="https://mangabuff.ru/manga/work/1/2">Том 1 Глава 2</a>
        <a href="https://mangabuff.ru/manga/work/1/1">Том 1 Глава 1</a>
      </div><div>Настройки</div>
    """
    fetch = MagicMock(return_value=(page, title_url))
    monkeypatch.setattr(engine, "fetch", fetch)
    try:
        result = engine.manga(title_url)
    finally:
        engine.close()

    assert [chapter["link"] for chapter in result["chapters"]] == [
        "https://mangabuff.ru/manga/work/1/2",
        "https://mangabuff.ru/manga/work/1/1",
    ]
    fetch.assert_called_once_with(title_url, engine.source.data["manga_complete"])
    assert "chapters_from_page" in engine.source.data["manga_complete"]


def test_secondary_page_variables_and_pagination(monkeypatch):
    from app.vendor.mwx.engine import Engine, Source
    from pathlib import Path
    config = {"host": "https://site.test", "manga_complete": {
        "title": {"token1": "<title>", "token2": "</title>"},
        "chapters_from_page": {"token1": "feed=", "token2": ";",
                               "next": {"token1": "next=", "token2": ";"}},
        "add_chapter": {"next": "item:", "link": {"token1": "[", "token2": "]",
            "replace": {"prefix": "%%host%%%%path%%/"}}, "title": {"token1": "{", "token2": "}"}}}}
    pages = {"https://site.test/title": "<title>Title</title>feed=https://api.test/chapters;",
             "https://api.test/chapters": "item:[one]{Chapter 1}next=https://api.test/more;",
             "https://api.test/more": "item:[two]{Chapter 2}"}
    engine = Engine(Source(Path("test.json"), config))
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: (pages[url], url))
    metadata = engine.manga("https://site.test/title")
    assert [c["link"] for c in metadata["chapters"]] == ["https://api.test/chapters/one", "https://api.test/more/two"]


def test_unicomics_expands_all_pages(monkeypatch):
    engine = MwxEngine("unicomics", hosts=frozenset({"unicomics.ru"}))
    calls = []
    def fetch(url, section=None):
        calls.append(url)
        index = "1" if url.endswith("test") else url.rsplit("/", 1)[1]
        return ('new Paginator("paginator1", 3, 20, 1, "/comics/online/test/");'
                + f'<img id="image" src="https://ii1.unicomics.ru/{index}.jpg">', url)
    monkeypatch.setattr(engine, "fetch", fetch)
    try:
        assert len(engine.chapter("https://unicomics.ru/comics/online/test")) == 3
        assert calls[-1].endswith("/3")
    finally:
        engine.close()


@pytest.mark.asyncio
async def test_proxy_routes_to_signed_source_and_rejects_bad_token(monkeypatch):
    provider = MwxChapterProvider(SPEC)
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    monkeypatch.setattr(provider, "fetch_image", served_image)
    app = FastAPI()
    app.include_router(api.router)
    token = provider.image_url("https://read.yagami.me/a.png", "https://read.yagami.me/chapter").rsplit("/",1)[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/images/" + token)).content == png()
        assert (await client.get("/images/invalid")).status_code == 404


@pytest.mark.asyncio
async def test_proxy_retries_transient_source_failure(monkeypatch):
    provider = MwxChapterProvider(SPEC)
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    calls = 0

    async def fetch_image(url, chapter):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("temporary CDN timeout")
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_image", fetch_image)
    app = FastAPI()
    app.include_router(api.router)
    token = provider.image_url("https://read.yagami.me/a.png", "https://read.yagami.me/chapter").rsplit("/", 1)[1]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/images/" + token)
    assert response.content == png()
    assert calls == 2


POISK_SPEC = {"parser": "mangapoisk", "name": "MangaPoisk", "language": "ru",
              "html_hosts": ["mangapoisk.dev"], "image_hosts": ["static2.mangapoisk.dev"],
              "cover_hosts": ["static2.mangapoisk.dev"], "enabled": True}


def proxy_app():
    app = FastAPI()
    app.include_router(api.router)
    return app


def token_for(provider, url, chapter):
    return provider.image_url(url, chapter).rsplit("/", 1)[1]


# Semaphores are always built inside the test rather than reused from the
# module: asyncio.Semaphore binds to a loop lazily and only once contended,
# which is exactly what these tests do, so a contended module global would bind
# to this test's function-scoped loop and poison every async test after it.

# Every test below blocks a pool worker deliberately, which nothing else in the
# suite does. Its threading.Event has to be set on every path out, including a
# failing assert: the runner closes each loop with `shutdown_default_executor`,
# and one worker still waiting holds the whole suite for THREAD_JOIN_TIMEOUT --
# five minutes. Hence the `finally` in each of them.

CHAPTER_URL = "https://read.yagami.me/chapter"


def _blocking_run(release: threading.Event, entered: list, lock: threading.Lock):
    """Stands in for `_run`: synchronous, and it runs off the loop."""

    def run(*args, **kwargs):
        with lock:
            entered.append(1)
        release.wait(5)
        return []

    return run


@pytest.mark.asyncio
async def test_a_slot_is_not_returned_while_its_thread_still_runs(monkeypatch):
    """The whole point: a caller giving up does not make the source free.

    `asyncio.to_thread` cannot be cancelled, so the `wait_for` below ends the
    coroutine and nothing else. If the slot went back with it, the next reader
    would open a second connection to a source that has not answered the first.
    """
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=1, image=1)
    release, entered, lock = threading.Event(), [], threading.Lock()
    monkeypatch.setattr(provider, "_run", _blocking_run(release, entered, lock))
    try:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 0.3)
        second = asyncio.create_task(provider.get_pages(CHAPTER_URL))
        await asyncio.sleep(0.3)
        with lock:
            assert entered == [1]
        assert not second.done()
        release.set()
        assert (await asyncio.wait_for(second, 5)).pages == ()
    finally:
        release.set()


@pytest.mark.asyncio
async def test_a_stalled_source_cannot_fill_the_thread_pool(monkeypatch):
    """Readers arriving one after another must not each add a worker.

    Sequential on purpose. Ten simultaneous callers all time out at the same
    instant and none of them gets to reuse a freed slot, so the arrival pattern
    that actually costs anything is this one: somebody gives up, somebody else
    arrives, and the source is handed a fresh thread every time.
    """
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=1)
    release, entered, lock = threading.Event(), [], threading.Lock()
    monkeypatch.setattr(provider, "_run", _blocking_run(release, entered, lock))
    try:
        for _ in range(10):
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 0.05)
        with lock:
            assert len(entered) == 2
    finally:
        release.set()


@pytest.mark.asyncio
async def test_the_slot_comes_back_after_success_and_after_failure(monkeypatch):
    """A release that only happens on one path is a source that stops for good."""
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=1, image=1)
    monkeypatch.setattr(provider, "_run", lambda *args, **kwargs: [])
    for _ in range(3):
        assert (await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 5)).pages == ()

    def failing(*args, **kwargs):
        raise ParserError("source is unreadable")

    monkeypatch.setattr(provider, "_run", failing)
    with pytest.raises(ParserError):
        await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 5)

    monkeypatch.setattr(provider, "_run", lambda *args, **kwargs: [])
    assert (await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 5)).pages == ()


@pytest.mark.asyncio
async def test_html_work_does_not_wait_behind_a_page_image(monkeypatch):
    """A chapter being read must not stop the catalogue reading the same source."""
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=1)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(8))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    in_flight, release = asyncio.Event(), asyncio.Event()

    async def fetch_image(url, chapter):
        in_flight.set()
        await asyncio.wait_for(release.wait(), 5)
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_image", fetch_image)
    monkeypatch.setattr(provider, "_run", lambda *args, **kwargs: [])
    token = token_for(provider, "https://read.yagami.me/a.png", "https://read.yagami.me/chapter")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app()),
                                 base_url="http://test") as client:
        image = asyncio.create_task(client.get("/images/" + token))
        await asyncio.wait_for(in_flight.wait(), 5)
        # The image holds the source's only image slot; the HTML side is free.
        pages = await asyncio.wait_for(provider.get_pages("https://read.yagami.me/chapter"), 2)
        assert pages.pages == ()
        release.set()
        assert (await asyncio.wait_for(image, 5)).content == png()


@pytest.mark.asyncio
async def test_per_source_image_limit_is_honoured(monkeypatch):
    provider = MwxChapterProvider(SPEC)
    provider.limits = SourceLimits.create(html=2, image=2)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(16))
    monkeypatch.setattr(api.chapter_provider_registry, "get", lambda key: provider)
    live, peak = 0, 0

    async def fetch_image(url, chapter):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.05)
        live -= 1
        return png(), url, "image/png"

    monkeypatch.setattr(provider, "fetch_image", fetch_image)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app()),
                                 base_url="http://test") as client:
        responses = await asyncio.gather(*(
            client.get("/images/" + token_for(
                provider, f"https://read.yagami.me/{index}.png", "https://read.yagami.me/chapter"))
            for index in range(5)
        ))
    assert [response.content for response in responses] == [png()] * 5
    assert peak == 2


@pytest.mark.asyncio
async def test_a_busy_source_does_not_starve_the_others(monkeypatch):
    """The reason the per-source budget is taken before the process-wide one.

    The other way round, tasks merely queueing behind a busy source's own limit
    hold process-wide slots, and a second source never gets one at all.
    """
    busy, free = MwxChapterProvider(SPEC), MwxChapterProvider(POISK_SPEC)
    busy.limits = SourceLimits.create(html=2, image=1)
    free.limits = SourceLimits.create(html=2, image=1)
    monkeypatch.setattr(api, "_image_slots", asyncio.Semaphore(3))
    monkeypatch.setattr(api.chapter_provider_registry, "get",
                        lambda key: busy if key == busy.key else free)
    in_flight, release = asyncio.Event(), asyncio.Event()

    async def blocked(url, chapter):
        in_flight.set()
        await asyncio.wait_for(release.wait(), 5)
        return png(), url, "image/png"

    monkeypatch.setattr(busy, "fetch_image", blocked)
    monkeypatch.setattr(free, "fetch_image", served_image)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app()),
                                 base_url="http://test") as client:
        stuck = [asyncio.create_task(client.get("/images/" + token_for(
            busy, f"https://read.yagami.me/{index}.png", "https://read.yagami.me/chapter")))
            for index in range(3)]
        await asyncio.wait_for(in_flight.wait(), 5)
        await asyncio.sleep(0.05)  # let the other two queue on busy's image slot
        other = await asyncio.wait_for(client.get("/images/" + token_for(
            free, "https://static2.mangapoisk.me/a.png",
            "https://mangapoisk.me/manga/test/chapter/1-1")), 2)
        assert other.content == png()
        release.set()
        assert all(response.content == png() for response in await asyncio.gather(*stuck))


def test_every_proxied_mwx_provider_exposes_both_limits():
    """_image_budget reaches any mwx-* provider, so each one needs the pair."""
    providers = [chapter_provider_registry.get(key)
                 for key in chapter_provider_registry.keys() if key.startswith("mwx-")]
    assert providers
    for provider in providers:
        assert provider.limits.html_slots is not provider.limits.image_slots


def test_manifest_enables_only_complete_source_specs():
    for spec in json.loads(MANIFEST.read_text("utf-8")):
        if spec["enabled"]:
            assert spec["html_hosts"] and spec["image_hosts"] and spec["language"]
            # Covers are proxied from a stable path that nginx holds for a week,
            # so an unlisted cover host is an unlisted host whose answer outlives
            # the request. Every enabled source has to say where its covers live.
            assert spec["cover_hosts"]
            assert all(not set(host) & set("*?[")
                       for host in spec["html_hosts"] + spec["image_hosts"] + spec["cover_hosts"])
            # Widening never applies to the HTML side and is never expressed as
            # pattern syntax; the rule itself is asserted from the data, so a
            # careless edit to any source has to pass this too.
            assert not any(key.startswith("html_host") and key != "html_hosts" for key in spec)
            for kind in ("image", "cover"):
                hosts = HostAllowList.from_spec(spec[f"{kind}_hosts"],
                                                spec.get(f"{kind}_host_shards", ()))
                for shard in spec.get(f"{kind}_host_shards", ()):
                    prefix, domain = shard["prefix"], shard["domain"]
                    assert f"{prefix}1.{domain}" in hosts
                    assert domain + ".evil.test" not in hosts
                    assert "evil" + domain not in hosts
                    assert f"{prefix}1.{domain}.evil.test" not in hosts


def test_duplicate_genre_labels_normalize_to_one_slug():
    from app.services.genres import genre_slug
    labels = ["Action / Adventure", "Action - Adventure"]
    assert len({genre_slug(label) for label in labels}) == 1


# MangaBuff was the pilot source and carried its own provider class until it
# became an ordinary manifest entry. Its chapter images come from numbered CDN
# shards -- c3 today, c4 the day the source adds one -- which is the single
# thing no exact host list could express, so the rule and its near misses are
# pinned here rather than left to a live probe.

MANGABUFF = next(spec for spec in json.loads(MANIFEST.read_text("utf-8"))
                 if spec["parser"] == "mangabuff")


def mangabuff():
    return chapter_provider_registry.get("mwx-mangabuff")


@pytest.mark.parametrize("url", [
    # c4 was never served to us; the whole point is that it works on the day
    # MangaBuff adds it, without a deploy.
    "https://c4.mangabuff.ru/chapters/test/1.jpeg",
    "https://C3.MANGABUFF.RU/chapters/test/1.jpeg",
    "https://mangabuff.ru/cover.jpg",
])
def test_numbered_image_shards_and_the_exact_host_are_allowed(url):
    assert normalize_public_url(url, mangabuff().image_hosts)


@pytest.mark.parametrize("url", [
    "https://mangabuff.ru.evil.test/a", "https://c3.mangabuff.ru.evil.test/a",
    "https://evilmangabuff.ru/a", "https://c3.evil.mangabuff.ru/a",
    "https://cx.mangabuff.ru/a", "https://c.mangabuff.ru/a",
    "https://c3.mangabuff.ru./a", "https://c٣.mangabuff.ru/a",
    "https://c3.mangabuff.ru:8443/a", "https://x@c3.mangabuff.ru/a",
])
def test_shards_do_not_widen_past_one_numbered_label(url):
    with pytest.raises(ValueError):
        normalize_public_url(url, mangabuff().image_hosts)


def test_html_hosts_stay_exact_where_images_shard():
    """The HTML side is identity: its URLs are stored as source_title_id."""
    with pytest.raises(ValueError):
        normalize_public_url("https://c3.mangabuff.ru/manga/x", mangabuff().html_hosts)


def test_a_token_is_minted_only_for_an_admissible_host():
    """/api/mwx/images/{token} trusts the URL inside the JWT, so this is the gate."""
    provider, chapter = mangabuff(), "https://mangabuff.ru/manga/test/1/1"
    assert "/api/mwx/images/" in provider.image_url("https://c4.mangabuff.ru/p.jpg", chapter)
    with pytest.raises(ValueError):
        provider.image_url("https://c4.mangabuff.ru.evil.test/p.jpg", chapter)


@pytest.mark.asyncio
async def test_admitting_a_shard_does_not_admit_its_redirects(monkeypatch):
    monkeypatch.setattr("app.services.mwx_transport.check_public_dns_async", _no_dns_check)
    calls = []

    def upstream(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(ValueError):
            await fetch_public_async(client, "https://c3.mangabuff.ru/a",
                                     hosts=mangabuff().image_hosts, headers={}, image=True)
    assert calls == ["https://c3.mangabuff.ru/a"]


@pytest.mark.parametrize("change", [
    {"image_host_shards": [{"prefix": "c", "domain": "ru"}]},
    {"image_host_shards": [{"prefix": "c", "domain": "other-site.test"}]},
    {"image_host_shards": [{"prefix": "c*", "domain": "mangabuff.ru"}]},
    {"image_host_pattern": "c*.mangabuff.ru"},
])
def test_a_malformed_widening_rule_fails_at_construction(change):
    """build_mwx_providers runs at import, so this takes the process down loudly."""
    with pytest.raises(ValueError):
        MwxChapterProvider({**MANGABUFF, **change})


def test_mangabuff_chapters_use_the_generic_numbering():
    chapters = mangabuff().chapters_from_metadata({"chapters": [
        {"link": "https://mangabuff.ru/manga/test/1/95", "title": "Том 1\n Глава 95"},
        {"link": "https://mangabuff.ru/manga/test/1/1.50", "title": "Глава 1.5"},
    ]})
    assert [(c.chapter_number, c.volume_number) for c in chapters] == [("95", "1"), ("1.5", None)]
    assert chapters[0].title == "Том 1 Глава 95"
    assert chapters[0].external_url is None


def test_mangabuff_alternative_names_are_read_from_the_title_page(monkeypatch):
    """No recipe field addresses this block, and import dedup reads alt_titles."""
    monkeypatch.setattr("app.vendor.mwx.engine.Engine.manga",
                        lambda *args, **kwargs: {"title": "Бог смерти"})
    engine = MwxEngine("mangabuff", hosts=frozenset(MANGABUFF["html_hosts"]))
    engine.title_html = '<h3 class="manga__name-alt"><span>Death God</span><span>死神</span></h3>'
    try:
        result = engine.manga("https://mangabuff.ru/manga/bog-smerti")
    finally:
        engine.close()
    assert result["alt_titles"] == ["Death God", "死神"]


def test_mangabuff_genres_are_the_linked_subset_of_its_tag_block(monkeypatch):
    """Its recipe has add_tags only, and snapshots are built from genres."""
    monkeypatch.setattr("app.vendor.mwx.engine.Engine.manga", lambda *args, **kwargs: {})
    engine = MwxEngine("mangabuff", hosts=frozenset(MANGABUFF["html_hosts"]))
    engine.title_html = (
        '<a href="https://mangabuff.ru/genres/action" class="tags__item">Экшен</a>'
        '<a href="https://mangabuff.ru/tags/revenge" class="tags__item">Месть</a>'
    )
    try:
        assert engine.manga("https://mangabuff.ru/manga/bog-smerti")["genres"] == ["Экшен"]
    finally:
        engine.close()


def test_only_the_title_page_is_kept_for_alternative_names(monkeypatch):
    """The chapter-list pages fetched afterwards would otherwise overwrite it."""
    monkeypatch.setattr("app.services.chapter_providers.mwx.fetch_public",
                        lambda client, url, **kwargs: (url.encode(), url, "text/html"))
    engine = MwxEngine("mangabuff", hosts=frozenset(MANGABUFF["html_hosts"]))
    try:
        engine.fetch("https://mangabuff.ru/manga/bog-smerti")
        engine.fetch("https://mangabuff.ru/manga/bog-smerti/chapters?page=2")
    finally:
        engine.close()
    assert engine.title_html == "https://mangabuff.ru/manga/bog-smerti"


def test_duplicate_detection_checks_localized_and_alternative_names():
    from app.scripts.import_mwx_title import matching_titles
    row = SimpleNamespace(id=1, title="Other name", localized_titles={"ru": "Название"},
                          alt_titles=[{"en": "Unlimited Germancer"}])
    assert matching_titles([row], ["Unlimited Germancer"])
    assert matching_titles([row], ["Название"])
    assert not matching_titles([row], ["Unrelated title"])


# Covers were the one outbound path that accepted any public host, because the
# URL comes from the parsed title page and the manifest only recorded the hosts
# seen while fetching chapter pages. These pin the shape of the list that
# replaced `hosts=None`, and the two facts that make it a separate list.


def test_cover_hosts_are_not_the_chapter_image_hosts():
    """At least one enabled source fetches covers from a different CDN."""
    differ = [spec["parser"] for spec in json.loads(MANIFEST.read_text("utf-8"))
              if spec["enabled"] and set(spec["cover_hosts"]) != set(spec["image_hosts"])]
    assert differ


def test_broken_sources_are_not_registered():
    removed = {"manga-shi", "mangalib", "manganelo", "rawkuma", "wamanga", "yaoilib"}
    assert removed.isdisjoint(spec["parser"] for spec in json.loads(MANIFEST.read_text("utf-8")))
    assert {f"mwx-{parser}" for parser in removed}.isdisjoint(chapter_provider_registry.keys())


def test_timing_out_sources_are_disabled_rather_than_removed():
    """Disabled keeps the parser and the mappings it already matched.

    Removing the spec outright would orphan 986 source_title_mappings and cost
    another catalogue walk to rediscover them; a flag makes re-enabling free if
    the site comes back.
    """
    disabled = {"yagami"}
    specs = {spec["parser"]: spec for spec in json.loads(MANIFEST.read_text("utf-8"))}
    assert disabled <= specs.keys()
    assert not any(specs[parser]["enabled"] for parser in disabled)
    assert {f"mwx-{parser}" for parser in disabled}.isdisjoint(chapter_provider_registry.keys())


def test_a_source_may_take_its_covers_from_another_sources_cdn():
    """MangaTown serves covers from MangaHere's CDN, which is why deriving
    cover hosts from image hosts -- or from the source's own domain -- is wrong."""
    mangatown = chapter_provider_registry.get("mwx-mangatown")
    assert "fmcdn.mangahere.com" in mangatown.cover_hosts
    # ...and the separation runs both ways: a cover host is not thereby a page
    # host, so a hostile title page cannot smuggle chapter images through it.
    assert "fmcdn.mangahere.com" not in mangatown.image_hosts
    assert "zjcdn.mangahere.org" not in mangatown.cover_hosts


@pytest.mark.asyncio
async def test_a_cover_from_an_unlisted_host_is_never_requested():
    calls = []

    def upstream(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=png(), headers={"content-type": "image/png"})

    provider = MwxChapterProvider(SPEC)
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        provider.image_client.get = lambda: client
        with pytest.raises(ValueError):
            await provider.fetch_cover("https://read.yagami.me.evil.test/cover.png",
                                       "https://read.yagami.me/manga/1")
    assert calls == []
