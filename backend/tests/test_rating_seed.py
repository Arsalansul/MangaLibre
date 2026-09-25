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
