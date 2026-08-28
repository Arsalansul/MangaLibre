import logging
import json
from typing import Optional, List, Dict, Any, Tuple
from urllib.parse import urlencode

from tenacity import retry, stop_after_attempt, wait_exponential

import httpx
from redis import asyncio as aioredis

from app.core.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


class MangaDexService:
    """Сервис для работы с MangaDex API"""

    def __init__(self):
        self.base_url = settings.MANGADEX_BASE_URL
        self.cache_ttl = settings.MANGADEX_CACHE_TTL
        self._redis: Optional[aioredis.Redis] = None
        self._http_client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=30.0,
                headers={"Accept": "application/json"},
            )
        return self._http_client

    async def _get_redis(self) -> aioredis.Redis:
        if self._redis is None:
            self._redis = aioredis.from_url(
                settings.REDIS_URL,
                decode_responses=True,
            )
        return self._redis

    async def _cache_get(self, key: str) -> Optional[str]:
        try:
            redis = await self._get_redis()
            data = await redis.get(key)
            return data
        except Exception as e:
            logger.warning(f"Redis GET error: {e}")
            return None

    async def _cache_set(self, key: str, value: str) -> None:
        try:
            redis = await self._get_redis()
            await redis.set(key, value, ex=self.cache_ttl)
        except Exception as e:
            logger.warning(f"Redis SET error: {e}")

    def _cache_key(self, endpoint: str, params: List[Tuple[str, str]] = None) -> str:
        params_str = urlencode(params or [])
        return f"mangadex:{endpoint}:{hash(params_str)}"

    def _build_params(self, items: List[Tuple[str, Any]]) -> List[Tuple[str, str]]:
        """Преобразовать параметры в список кортежей для httpx (массивы → повторяющиеся ключи)"""
        result = []
        for key, value in items:
            if value is None:
                continue
            if isinstance(value, list):
                for v in value:
                    result.append((key, str(v)))
            elif isinstance(value, dict):
                for k, v in value.items():
                    result.append((f"{key}[{k}]", str(v)))
            else:
                result.append((key, str(value)))
        return result

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_manga_list(
        self,
        limit: int = 25,
        offset: int = 0,
        order: Optional[Dict[str, str]] = None,
        included_tags: Optional[List[str]] = None,
        excluded_tags: Optional[List[str]] = None,
        content_rating: Optional[List[str]] = None,
        type_filter: Optional[List[str]] = None,
        state: Optional[List[str]] = None,
        ids: Optional[List[str]] = None,
        created_at_since: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Получить список манги."""
        raw_params: List[Tuple[str, Any]] = [
            ("limit", limit),
            ("offset", offset),
            ("includes[]", ["cover_art", "author", "artist"]),
        ]

        if order:
            for k, v in order.items():
                raw_params.append((f"order[{k}]", v))
        if included_tags:
            raw_params.append(("includedTags[]", included_tags))
        if excluded_tags:
            raw_params.append(("excludedTags[]", excluded_tags))
        if content_rating:
            raw_params.append(("contentRating[]", content_rating))
        if type_filter:
            raw_params.append(("type[]", type_filter))
        if state:
            raw_params.append(("status[]", state))
        if ids:
            raw_params.append(("ids[]", ids))
        if created_at_since:
            raw_params.append(("createdAtSince", created_at_since))
        if title:
            raw_params.append(("title", title))

        params = self._build_params(raw_params)

        cache_key = self._cache_key("/manga", params)
        cached = await self._cache_get(cache_key)
        if cached:
            return json.loads(cached)

        client = await self._get_client()
        response = await client.get("/manga", params=params)
        response.raise_for_status()
        data = response.json()

        await self._cache_set(cache_key, json.dumps(data))
        return data

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_recent_chapters(
        self,
        limit: int = 50,
        translated_language: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Последние опубликованные главы в MangaDex (эндпоинт /chapter)"""
        lang = translated_language or ["ru"]
        raw_params: List[Tuple[str, Any]] = [
            ("limit", limit),
            ("offset", 0),
            ("translatedLanguage[]", lang),
            ("includes[]", ["scanlation_group", "manga"]),
            ("order[readableAt]", "desc"),
        ]
        params = self._build_params(raw_params)

        cache_key = self._cache_key("/chapter", params)
        cached = await self._cache_get(cache_key)
        if cached:
            return json.loads(cached)

        client = await self._get_client()
        response = await client.get("/chapter", params=params)
        response.raise_for_status()
        data = response.json()

        await self._cache_set(cache_key, json.dumps(data))
        return data

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_manga_detail(self, manga_id: str) -> Dict[str, Any]:
        """Получить детальную информацию о тайтле"""
        params = self._build_params([
            ("includes[]", ["cover_art", "author", "artist"]),
        ])

        cache_key = self._cache_key(f"/manga/{manga_id}", params)
        cached = await self._cache_get(cache_key)
        if cached:
            return json.loads(cached)

        client = await self._get_client()
        response = await client.get(f"/manga/{manga_id}", params=params)
        response.raise_for_status()
        data = response.json()

        await self._cache_set(cache_key, json.dumps(data))
        return data

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_chapters(
        self,
        manga_id: str,
        limit: int = 100,
        offset: int = 0,
        translated_language: Optional[List[str]] = None,
        order: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Получить список глав для тайтла"""
        raw_params: List[Tuple[str, Any]] = [
            ("limit", limit),
            ("offset", offset),
            ("includes[]", ["scanlation_group"]),
        ]

        if translated_language:
            raw_params.append(("translatedLanguage[]", translated_language))
        if order:
            for k, v in order.items():
                raw_params.append((f"order[{k}]", v))

        params = self._build_params(raw_params)

        cache_key = self._cache_key(f"/manga/{manga_id}/feed", params)
        cached = await self._cache_get(cache_key)
        if cached:
            return json.loads(cached)

        client = await self._get_client()
        response = await client.get(f"/manga/{manga_id}/feed", params=params)
        response.raise_for_status()
        data = response.json()

        await self._cache_set(cache_key, json.dumps(data))
        return data

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def search_manga(self, title: str) -> Dict[str, Any]:
        """Поиск манги по названию"""
        return await self.get_manga_list(
            limit=25,
            title=title,
            content_rating=["safe", "suggestive"],
        )

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_top_manga(self, limit: int = 25) -> Dict[str, Any]:
        """Получить топ манги по популярности"""
        return await self.get_manga_list(
            limit=limit,
            order={"followedCount": "desc"},
            content_rating=["safe", "suggestive"],
        )

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_recent_manga(self, limit: int = 25) -> Dict[str, Any]:
        """Получить недавно добавленную мангу"""
        return await self.get_manga_list(
            limit=limit,
            order={"createdAt": "desc"},
            content_rating=["safe", "suggestive"],
        )

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
    async def get_chapter_pages(self, chapter_id: str) -> Dict[str, Any]:
        """Получить URL сервера и список файлов страниц главы (MangaDex at-home)"""
        cache_key = f"mangadex:at-home:{chapter_id}"
        cached = await self._cache_get(cache_key)
        if cached:
            return json.loads(cached)

        client = await self._get_client()
        response = await client.get(f"/at-home/server/{chapter_id}")
        response.raise_for_status()
        data = response.json()

        await self._cache_set(cache_key, json.dumps(data))
        return data

    async def close(self):
        if self._http_client:
            await self._http_client.aclose()
        if self._redis:
            await self._redis.close()


# Singleton
mangadex_service = MangaDexService()
