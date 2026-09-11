from app.core.config import get_settings
from app.services.chapter_providers.base import (
    ChapterBatch,
    ChapterPages,
    ChapterProvider,
    ProviderCapabilities,
    SourceChapter,
    SourceTitleCandidate,
    TitleSearchProvider,
)
from app.services.chapter_providers.local import LocalChapterProvider
from app.services.chapter_providers.mangabuff import MwxMangabuffProvider
from app.services.chapter_providers.mwx import MwxSearchProvider, build_mwx_providers
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.chapter_providers.mangapdf import MangaPdfChapterProvider
from app.services.chapter_providers.nyora import (
    NyoraChapterProvider,
    NyoraSourceSpec,
    build_nyora_providers,
)
from app.services.chapter_providers.registry import ChapterProviderRegistry


settings = get_settings()
chapter_provider_registry = ChapterProviderRegistry()
chapter_provider_registry.register(MangaDexChapterProvider())
# Always registered, credentials or not: without it every already uploaded
# chapter would quietly stop being served (see registered_capabilities).
chapter_provider_registry.register(LocalChapterProvider())
mangabuff_provider = MwxMangabuffProvider()
chapter_provider_registry.register(mangabuff_provider)
_mwx_providers = build_mwx_providers()
for mwx_provider in _mwx_providers:
    chapter_provider_registry.register(mwx_provider)
mwx_search_provider = MwxSearchProvider((mangabuff_provider, *_mwx_providers))
chapter_provider_registry.register(MangaPdfChapterProvider(
    base_url=settings.MANGAPDF_API_URL,
    timeout=settings.MANGAPDF_TIMEOUT_SECONDS,
))
for nyora_provider in build_nyora_providers(
    settings.NYORA_SOURCES,
    base_url=settings.NYORA_BRIDGE_URL,
    public_url=settings.NYORA_IMAGE_PUBLIC_URL,
    timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS,
):
    chapter_provider_registry.register(nyora_provider)

__all__ = [
    "ChapterBatch",
    "ChapterPages",
    "ChapterProvider",
    "ChapterProviderRegistry",
    "LocalChapterProvider",
    "MangaDexChapterProvider",
    "MangaPdfChapterProvider",
    "NyoraChapterProvider",
    "NyoraSourceSpec",
    "ProviderCapabilities",
    "SourceChapter",
    "SourceTitleCandidate",
    "TitleSearchProvider",
    "MwxSearchProvider",
    "mwx_search_provider",
    "build_nyora_providers",
    "chapter_provider_registry",
]
