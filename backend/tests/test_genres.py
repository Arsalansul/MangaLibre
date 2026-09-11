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
