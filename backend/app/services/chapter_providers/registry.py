from __future__ import annotations

from app.services.chapter_providers.base import ChapterProvider


class ChapterProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ChapterProvider] = {}

    def register(self, provider: ChapterProvider) -> None:
        if not provider.key:
            raise ValueError("Chapter provider key cannot be empty")
        self._providers[provider.key] = provider

    def get(self, key: str) -> ChapterProvider:
        try:
            return self._providers[key]
        except KeyError as exc:
            available = ", ".join(sorted(self._providers)) or "none"
            raise LookupError(
                f"Unknown chapter provider {key!r}; available providers: {available}"
            ) from exc

    def keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers))

    async def close_all(self) -> None:
        for provider in self._providers.values():
            await provider.close()
