from app.services.genres import normalize_genre_name
from app.services.mwx_metadata import metadata_snapshot


def test_normalize_genre_name_keeps_real_labels_and_rejects_parser_noise():
    assert normalize_genre_name("Boys' Love") == "Boys' Love"
    assert normalize_genre_name("4-koma") == "4-koma"
    assert normalize_genre_name("291.3K") is None
    assert normalize_genre_name("6 months ago") is None
    assert normalize_genre_name("Home") is None
    assert normalize_genre_name(".wp-block{color:red}") is None


def test_mwx_snapshot_filters_broken_html_genre_extraction():
    provider = type("Provider", (), {
        "language": "en",
        "capabilities": type("Capabilities", (), {"supported_languages": frozenset({"en"})})(),
        "spec": {},
    })()
    snapshot = metadata_snapshot(provider, {
        "title": "Example",
        "genres": ["Action", "291.3K", "Home", ".wp-block{color:red}", "Sci-Fi"],
    })
    assert snapshot["genres"] == ["Action", "Sci-Fi"]


def test_mwx_snapshot_drops_an_entire_unbounded_genre_capture():
    provider = type("Provider", (), {
        "language": "en",
        "capabilities": type("Capabilities", (), {"supported_languages": frozenset({"en"})})(),
        "spec": {},
    })()
    snapshot = metadata_snapshot(provider, {"title": "Example", "genres": ["Action"] * 33})
    assert snapshot["genres"] == []


def test_alias_key_folds_the_spellings_one_label_arrives_in():
    from app.services.genre_vocabulary import alias_key

    assert alias_key("Boys' Love") == alias_key("boys-love") == alias_key("  BOYS   LOVE ")
    assert alias_key("Action / Adventure") == alias_key("action-adventure")


def test_every_historical_spelling_resolves_to_a_canonical_row():
    from app.services.genre_vocabulary import CANON, MERGE, alias_key, iter_aliases

    aliases = dict(iter_aliases())
    # The rows the merge deletes have to stay reachable, or the importer that
    # sent "сверъестественное" for months starts founding the row again.
    for spelling, targets in MERGE.items():
        if len(targets) == 1:
            assert aliases[alias_key(spelling)] == targets[0], spelling
    for slug, (_kind, name_ru, name_en) in CANON.items():
        assert aliases[alias_key(name_ru)] == slug
        assert aliases[alias_key(name_en)] == slug


def test_the_vocabulary_is_split_between_the_two_filter_controls():
    from app.services.genre_vocabulary import CANON

    kinds = {kind for kind, _ru, _en in CANON.values()}
    assert kinds == {"genre", "tag"}
    # The Genre control is meant to be readable at a glance; the Tag one is the
    # long list. If a merge ever pushes genres past this, it is a mistake.
    assert sum(1 for kind, _ru, _en in CANON.values() if kind == "genre") <= 30


async def _resolve(label, rows):
    from app.services.genres import resolve_genre_id

    class _Db:
        async def scalar(self, statement):
            return rows.get(str(statement.whereclause.right.value))

    return await resolve_genre_id(_Db(), label)


def test_resolve_genre_id_finds_a_row_through_its_alias():
    import asyncio

    assert asyncio.run(_resolve("сверъестественное", {"сверъестественное": 14})) == 14


def test_resolve_genre_id_skips_a_label_outside_the_vocabulary():
    import asyncio

    # Nothing is created: an unknown label used to become a filter option, and
    # a vocabulary anyone can extend is one nobody can filter by.
    assert asyncio.run(_resolve("Totally New Tag", {})) is None
    assert asyncio.run(_resolve("291.3K", {})) is None
