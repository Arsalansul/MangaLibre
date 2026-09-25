"""The shape of `catalog_metadata`, checked against every implementation.

`CatalogMetadataProvider` is `runtime_checkable`, and that only ever asks
whether the method exists -- never what it takes. A provider that missed the
`fallback_title` keyword still passes `isinstance` in `mwx_catalog.fetch` and
then raises `TypeError` on the call, which the queue records as an ordinary
failure: three attempts spent, candidate parked in `failed`, and nothing in the
message to say the fault was ours. That is the same shape of silent loss this
keyword was added to repair, so it is worth one test.
"""
import inspect

import pytest

from app.services.chapter_providers.base import CatalogMetadataProvider
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.chapter_providers.mwx import MwxChapterProvider
from app.services.chapter_providers.nyora import NyoraChapterProvider


@pytest.mark.parametrize(
    "provider_class",
    [NyoraChapterProvider, MwxChapterProvider, MangaDexChapterProvider],
)
def test_every_implementation_accepts_the_name_the_queue_already_holds(provider_class):
    parameter = inspect.signature(
        provider_class.catalog_metadata
    ).parameters.get("fallback_title")
    assert parameter is not None, (
        f"{provider_class.__name__} would raise TypeError when the queue offers"
        " the name it filed the candidate under"
    )
    # Keyword-only, so the argument cannot be passed by position and no
    # implementation can reorder it; defaulted, so a caller with no name to
    # offer -- a script, a test, a source that always names its works -- keeps
    # working unchanged.
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is None


def test_the_protocol_itself_carries_the_keyword():
    """Otherwise the implementations agree with each other and not with it."""
    parameter = inspect.signature(
        CatalogMetadataProvider.catalog_metadata
    ).parameters["fallback_title"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is None
