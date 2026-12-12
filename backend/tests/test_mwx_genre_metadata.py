"""Exercise the shipped recipes through the adapter and neutral snapshot."""
from types import SimpleNamespace

import pytest

from app.services.chapter_providers.mwx import MwxEngine
from app.services.mwx_metadata import metadata_snapshot


@pytest.mark.parametrize("parser,html,expected", [
    ("mangapoisk", '<b>Жанр:</b><a href="/genre/action">Экшен</a>'
     '<a href="/genre/drama">Драма</a><b class="label">Год:</b>',
     ["Экшен", "Драма"]),
    ("unicomics", '<a href="/home">Home</a><a href="search/1030-1/action">Экшен</a>'
     '<a href="search/1030-1/drama"><span>Драма</span></a>', ["Экшен", "Драма"]),
    ("mangarawclub", '<a href="/home">Home</a>'
     '<a href="/browse-comics/?genre_included=Action&minchaps=0" title="Action Genre" class="property-item">\nAction\n </a>'
     '<a href="/browse-comics/?genre=drama">Drama</a>', ["Action", "Drama"]),
    ("weebcentral", '<li><strong>Tags(s):</strong>'
     '<a class="link-hover">Action</a><a class="link-hover">Drama</a></li>'
     '<a class="link-hover">Navigation</a>', ["Action", "Drama"]),
])
def test_recipe_categories_reach_snapshot(monkeypatch, parser, html, expected):
    engine = MwxEngine(parser, hosts=None)
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: (html, url))
    metadata = engine.manga("https://example.test/title", include_chapters=False)
    provider = SimpleNamespace(language="en", parser=parser, spec={})
    assert metadata["tags"] == expected
    assert metadata_snapshot(provider, metadata)["genres"] == expected

    # A title with no category links remains empty rather than acquiring UI text.
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: ("<nav>Home</nav>", url))
    empty = engine.manga("https://example.test/empty", include_chapters=False)
    assert metadata_snapshot(provider, empty)["genres"] == []


def test_promoted_tags_still_obey_snapshot_noise_limit(monkeypatch):
    engine = MwxEngine("weebcentral", hosts=None)
    html = '<li><strong>Tags(s):</strong>' + ''.join(
        f'<a class="link-hover">Category {i}</a>' for i in range(33)
    ) + '</li>'
    monkeypatch.setattr(engine, "fetch", lambda url, section=None: (html, url))
    metadata = engine.manga("https://example.test/title", include_chapters=False)
    provider = SimpleNamespace(language="en", parser="weebcentral", spec={})
    assert len(metadata["genres"]) == 33
    assert metadata_snapshot(provider, metadata)["genres"] == []
