from app.services.chapter_providers.base import (
    ChapterBatch,
    ChapterPages,
    ChapterProvider,
    ProviderCapabilities,
    SourceChapter,
)
from app.services.chapter_providers.mangadex import MangaDexChapterProvider
from app.services.chapter_providers.registry import ChapterProviderRegistry


chapter_provider_registry = ChapterProviderRegistry()
chapter_provider_registry.register(MangaDexChapterProvider())

__all__ = [
    "ChapterBatch",
    "ChapterPages",
    "ChapterProvider",
    "ChapterProviderRegistry",
    "MangaDexChapterProvider",
    "ProviderCapabilities",
    "SourceChapter",
    "chapter_provider_registry",
]
