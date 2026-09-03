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
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.chapter_providers.mangapdf import MangaPdfChapterProvider
from app.services.chapter_providers.nyora import NyoraDemonicScansChapterProvider
from app.services.chapter_providers.registry import ChapterProviderRegistry


settings = get_settings()
chapter_provider_registry = ChapterProviderRegistry()
chapter_provider_registry.register(MangaDexChapterProvider())
chapter_provider_registry.register(MangaPdfChapterProvider(
    base_url=settings.MANGAPDF_API_URL,
    timeout=settings.MANGAPDF_TIMEOUT_SECONDS,
))
chapter_provider_registry.register(NyoraDemonicScansChapterProvider(
    base_url=settings.NYORA_BRIDGE_URL,
    public_url=settings.NYORA_BRIDGE_PUBLIC_URL,
    timeout=settings.NYORA_BRIDGE_TIMEOUT_SECONDS,
))

__all__ = [
    "ChapterBatch",
    "ChapterPages",
    "ChapterProvider",
    "ChapterProviderRegistry",
    "MangaDexChapterProvider",
    "MangaPdfChapterProvider",
    "NyoraDemonicScansChapterProvider",
    "ProviderCapabilities",
    "SourceChapter",
    "SourceTitleCandidate",
    "TitleSearchProvider",
    "chapter_provider_registry",
]
