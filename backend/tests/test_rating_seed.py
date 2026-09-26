from app.services.chapter_providers.mwx import aggregate_rating_from_html


def test_schema_rating_is_normalized_to_ten_points():
    page = """
    <meta content="5" itemprop="bestRating">
    <meta itemprop="ratingValue" content="4.12">
    <meta content="193" itemprop="ratingCount">
    """
    assert aggregate_rating_from_html(page) == (8.24, 193)


def test_encoded_json_rating_is_supported():
    page = (
        "&quot;aggregateRating&quot;:{&quot;bestRating&quot;:5,"
        "&quot;ratingValue&quot;:3.85,&quot;ratingCount&quot;:13}"
    )
    assert aggregate_rating_from_html(page) == (7.7, 13)


def test_missing_vote_count_is_not_a_seed():
    assert aggregate_rating_from_html('<meta itemprop="ratingValue" content="9.8">') is None


def test_a_single_vote_is_not_an_aggregate():
    """Manga Geko's markup, copied from a live page.

    Every one of its title pages carries this exact block -- the maximum
    score, one vote -- beside the words "After 20 chapters ratings will be
    unlocked". Read at face value it normalizes to a perfect 10, and it is
    how 1027 titles came to be seeded at exactly (10.0, 1).
    """
    page = """
    <meta itemprop="ratingValue" content="5">
    <meta itemprop="ratingCount" content="1">
    <meta itemprop="bestRating" content="5">
    """
    assert aggregate_rating_from_html(page) is None


def test_two_votes_are_enough():
    """The floor is where the placeholder stops, not a quality bar.

    MangaPoisk and YaoiPoisk have never published a count below two, so
    raising this further would start discarding ratings that are real.
    """
    page = """
    <meta itemprop="ratingValue" content="5">
    <meta itemprop="ratingCount" content="2">
    <meta itemprop="bestRating" content="5">
    """
    assert aggregate_rating_from_html(page) == (10.0, 2)
