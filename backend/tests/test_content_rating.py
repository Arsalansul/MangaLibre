from app.services.content_rating import (
    EXPLICIT, MATURE, SAFE, SUGGESTIVE, from_genres, from_mangadex, is_public,
)


def test_demographics_are_mature_but_remain_public():
    rating = from_genres(["сэйнэн"], mature=True)
    assert rating == MATURE
    assert is_public(rating)


def test_erotic_and_explicit_labels_are_restricted():
    assert from_genres(["Эротика"], mature=True) == SUGGESTIVE
    assert from_genres(["Инцест"]) == SUGGESTIVE
    assert from_genres(["Хентай"]) == EXPLICIT
    assert not is_public(SUGGESTIVE)
    assert not is_public(EXPLICIT)


def test_non_erotic_adult_tags_use_the_public_mature_tier():
    assert from_genres(["Для взрослых"]) == MATURE
    assert from_genres(["Этти"]) == MATURE
    assert from_genres(["Sexual Violence"]) == MATURE


def test_mangadex_vocabulary_maps_to_local_levels():
    assert from_mangadex("safe") == SAFE
    assert from_mangadex("suggestive") == SUGGESTIVE
    assert from_mangadex("erotica") == SUGGESTIVE
    assert from_mangadex("pornographic") == EXPLICIT
