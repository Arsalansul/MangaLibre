import hashlib
import asyncio
import logging
import json
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple

import httpx
from redis import asyncio as aioredis

from app.core.config import get_settings
from app.services.single_flight import SingleFlight

logger = logging.getLogger(__name__)
settings = get_settings()

# A node is good for about fifteen minutes. Five keeps every entry well inside
# that, with room for the slowest reader's last page to finish streaming after
# the entry was written. Higher and readers start meeting a node that has
# stopped answering; lower and one chapter open costs an At-Home lookup a
# minute, which is what the reader-side node URL used to buy and no longer does.
AT_HOME_CACHE_TTL = 300

# MangaDex feed endpoints default to a narrower content-rating set.  That is
# useful for an anonymous catalogue, but wrong for a refresh of a title we
# already store: a pornographic title then returns an empty feed even though
# its chapters still exist, and the sweep retires every one of them.  Always
# make the intended set explicit on per-title feeds.
MANGADEX_FEED_CONTENT_RATINGS = ("safe", "suggestive", "erotica", "pornographic")


class MangaDexService:
    """Сервис для работы с MangaDex API"""

    def __init__(self):
        self.base_url = settings.MANGADEX_BASE_URL
        self.cache_ttl = settings.MANGADEX_CACHE_TTL
        self._redis: Optional[aioredis.Redis] = None
        self._http_client: Optional[httpx.AsyncClient] = None
        # On the service rather than on `MangaDexChapterProvider`, because the
        # provider is not the only caller: search, `sync_service`, the rating
        # seed and the catalogue all hold this same module-level instance. A
        # ceiling on the provider alone would bound the one caller that already
        # goes one title at a time and leave the rest unbounded.
        self._slots = asyncio.Semaphore(settings.MANGADEX_API_CONCURRENCY)
        # One At-Home lookup per chapter in flight at a time. A chapter's
        # twenty image requests arrive together and each resolves the node
        # itself, so a cold entry -- or a Redis blip, which reads as a miss
        # here -- used to buy a lookup per request where one answers them all.
        # On the instance for the reason single_flight.py gives.
        self._at_home: SingleFlight[Dict[str, Any]] = SingleFlight()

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
                socket_connect_timeout=1.0,
                socket_timeout=1.0,
            )
        return self._redis

    async def get_rating(self, manga_id: str) -> tuple[float, int] | None:
        """Return MangaDex's 10-point average and exact distribution size."""
        payload = await self._request_json(f"/statistics/manga/{manga_id}")
        rating = payload.get("statistics", {}).get(manga_id, {}).get("rating", {})
        average = rating.get("average")
        distribution = rating.get("distribution") or {}
        try:
            count = sum(int(value) for value in distribution.values())
            value = float(average)
        except (TypeError, ValueError):
            return None
        if count <= 0 or not 0 <= value <= 10:
            return None
        return round(value, 4), count

    @staticmethod
    def _retry_delay(response: Optional[httpx.Response], attempt: int) -> float:
        """Return a bounded delay, honoring MangaDex's Retry-After header."""
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after:
                try:
                    return min(max(float(retry_after), 0.0), 30.0)
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(retry_after)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=timezone.utc)
                        return min(max((retry_at - datetime.now(timezone.utc)).total_seconds(), 0.0), 30.0)
                    except (TypeError, ValueError):
                        pass
        return min(2 ** (attempt - 1), 10.0)

    async def _request_json(
        self,
        endpoint: str,
        params: Optional[List[Tuple[str, str]]] = None,
    ) -> Dict[str, Any]:
        """GET JSON with retries limited to network errors, 429 and server errors.

        The one way out of this service -- every public method below goes
        through here -- which is what makes a single semaphore around it a real
        ceiling rather than a ceiling on one caller.

        The retries are inside the slot on purpose. Backing off outside it
        would release ten throttled callers to sleep in parallel and come back
        together, which is the backoff arguing with itself; holding the slot
        while waiting for `Retry-After` is the whole of what makes 429 cost
        anything.
        """
        client = await self._get_client()
        last_error: Optional[Exception] = None
        async with self._slots:
            for attempt in range(1, 4):
                response: Optional[httpx.Response] = None
                try:
                    response = await client.get(endpoint, params=params)
                    response.raise_for_status()
                    return response.json()
                except httpx.RequestError as exc:
                    last_error = exc
                except httpx.HTTPStatusError as exc:
                    last_error = exc
                    if exc.response.status_code not in {408, 425, 429} and exc.response.status_code < 500:
                        raise

                if attempt < 3:
                    delay = self._retry_delay(response, attempt)
                    logger.warning(
                        "MangaDex request %s failed (attempt %s/3); retrying in %.1fs",
                        endpoint,
                        attempt,
                        delay,
                    )
                    await asyncio.sleep(delay)

        assert last_error is not None
        raise last_error

    async def _cache_get(self, key: str) -> Optional[str]:
        try:
            redis = await self._get_redis()
            data = await redis.get(key)
            return data
        except Exception as e:
            logger.warning(f"Redis GET error: {e}")
            return None

    async def _cache_set(self, key: str, value: str, ttl: Optional[int] = None) -> None:
        try:
            redis = await self._get_redis()
            await redis.set(key, value, ex=ttl or self.cache_ttl)
        except Exception as e:
            logger.warning(f"Redis SET error: {e}")

    async def _cache_get_json(self, key: str) -> Optional[Dict[str, Any]]:
        cached = await self._cache_get(key)
        if not cached:
            return None
        try:
            value = json.loads(cached)
            return value if isinstance(value, dict) else None
        except (json.JSONDecodeError, TypeError):
            logger.warning("Ignoring invalid JSON in MangaDex cache key %s", key)
            return None

    def _cache_key(self, endpoint: str, params: List[Tuple[str, str]] = None) -> str:
        payload = json.dumps(sorted(params or []), separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return f"mangadex:{endpoint}:{digest}"

    def _build_params(self, items: List[Tuple[str, Any]]) -> List[Tuple[str, str]]:
        """Преобразовать параметры в список кортежей для httpx (массивы → повторяющиеся ключи)"""
        result = []
        for key, value in items:
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                for v in value:
                    result.append((key, str(v)))
            elif isinstance(value, dict):
                for k, v in value.items():
                    result.append((f"{key}[{k}]", str(v)))
            else:
                result.append((key, str(value)))
        return result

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
        use_cache: bool = True,
        include_cover_gallery: bool = False,
    ) -> Dict[str, Any]:
        """Получить список манги."""
        if not 1 <= limit <= 100:
            raise ValueError("MangaDex manga page limit must be between 1 and 100")
        if offset < 0:
            raise ValueError("MangaDex offset must be non-negative")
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

        cache_params = [*params, ("local[coverGallery]", str(include_cover_gallery).lower())]
        cache_key = self._cache_key("/manga", cache_params)
        if use_cache:
            cached = await self._cache_get_json(cache_key)
            if cached is not None:
                return cached

        data = await self._request_json("/manga", params)
        if include_cover_gallery:
            data = await self._with_cover_gallery(data)

        if use_cache:
            await self._cache_set(cache_key, json.dumps(data))
        return data

    async def get_recent_chapters(
        self,
        limit: int = 50,
        translated_language: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Последние опубликованные главы в MangaDex (эндпоинт /chapter)"""
        if not 1 <= limit <= 100:
            raise ValueError("MangaDex chapter page limit must be between 1 and 100")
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
        cached = await self._cache_get_json(cache_key)
        if cached is not None:
            return cached

        data = await self._request_json("/chapter", params)

        await self._cache_set(cache_key, json.dumps(data))
        return data

    async def get_release_feed(
        self,
        limit: int = 100,
        offset: int = 0,
        translated_language: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Самые свежие главы во всём MangaDex, для обхода лент источников.

        Не `get_recent_chapters`: тот эндпоинт обслуживает страницу "последние
        обновления" и кешируется в Redis, потому что сотня читателей просит
        один и тот же список. Здесь запрос ровно один и делает его планировщик;
        кеш между ним и MangaDex означал бы проход, который каждые двадцать
        минут читает свой собственный предыдущий ответ и решает, что ничего не
        вышло. Тот же довод, что и у `get_chapters` выше.

        `includes[]=manga` -- чтобы из одного ответа собрать и главу, и
        произведение, к которому она относится: иначе на каждую главу пришёлся
        бы ещё один запрос к /manga.
        """
        if not 1 <= limit <= 100:
            raise ValueError("MangaDex chapter page limit must be between 1 and 100")
        if offset < 0:
            raise ValueError("MangaDex offset must be non-negative")
        raw_params: List[Tuple[str, Any]] = [
            ("limit", limit),
            ("offset", offset),
            ("includes[]", ["scanlation_group", "manga"]),
            ("order[readableAt]", "desc"),
        ]
        if translated_language:
            raw_params.append(("translatedLanguage[]", translated_language))

        return await self._request_json("/chapter", self._build_params(raw_params))

    async def get_manga_detail(
        self, manga_id: str, *, include_cover_gallery: bool = False,
    ) -> Dict[str, Any]:
        """Получить детальную информацию о тайтле"""
        params = self._build_params([
            ("includes[]", ["cover_art", "author", "artist"]),
        ])

        cache_params = [*params, ("local[coverGallery]", str(include_cover_gallery).lower())]
        cache_key = self._cache_key(f"/manga/{manga_id}", cache_params)
        cached = await self._cache_get_json(cache_key)
        if cached is not None:
            return cached

        data = await self._request_json(f"/manga/{manga_id}", params)
        if include_cover_gallery:
            data = await self._with_cover_gallery(data)

        await self._cache_set(cache_key, json.dumps(data))
        return data

    async def _with_cover_gallery(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Attach every MangaDex cover to its work using a paginated batch.

        `/manga` expands only the selected cover relationship. `/cover` is the
        source of the historical/volume gallery, and accepts a whole catalogue
        page at once, so this remains a bounded page walk rather than N+1.
        A cover-feed outage leaves the base payload intact; synchronization
        then preserves the last valid stored gallery.
        """
        works = [row for row in payload.get("data", []) if isinstance(row, dict) and row.get("id")]
        if not works:
            return payload
        try:
            cover_rows = []
            offset = 0
            while True:
                params = self._build_params([
                    ("limit", 100),
                    ("offset", offset),
                    ("manga[]", [row["id"] for row in works]),
                    ("order[volume]", "desc"),
                ])
                page = await self._request_json("/cover", params)
                rows = page.get("data", [])
                cover_rows.extend(rows)
                offset += len(rows)
                if len(rows) < 100 or offset >= int(page.get("total", offset)):
                    break
        except Exception as exc:
            logger.warning("MangaDex cover gallery request failed: %s", exc)
            return payload

        by_id = {row["id"]: row for row in works}
        known = {
            row["id"]: {
                relation.get("id")
                for relation in row.get("relationships", [])
                if relation.get("type") == "cover_art" and relation.get("id")
            }
            for row in works
        }
        for cover in cover_rows:
            if not isinstance(cover, dict) or not cover.get("id"):
                continue
            manga_id = next((
                relation.get("id")
                for relation in cover.get("relationships", [])
                if relation.get("type") == "manga" and relation.get("id")
            ), None)
            work = by_id.get(manga_id)
            if work is None or cover["id"] in known[manga_id]:
                continue
            work.setdefault("relationships", []).append({
                "id": cover["id"],
                "type": "cover_art",
                "attributes": cover.get("attributes") or {},
            })
            known[manga_id].add(cover["id"])
        return payload

    async def get_chapters(
        self,
        manga_id: str,
        limit: int = 100,
        offset: int = 0,
        translated_language: Optional[List[str]] = None,
        order: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Получить актуальную страницу feed глав.

        Feed намеренно не кешируется в Redis: PostgreSQL уже хранит последний
        успешный снимок, а Redis между ним и MangaDex делал refresh устаревшим.
        """
        if not 1 <= limit <= 100:
            raise ValueError("MangaDex chapter page limit must be between 1 and 100")
        if offset < 0:
            raise ValueError("MangaDex offset must be non-negative")
        raw_params: List[Tuple[str, Any]] = [
            ("limit", limit),
            ("offset", offset),
            ("includes[]", ["scanlation_group"]),
            ("contentRating[]", MANGADEX_FEED_CONTENT_RATINGS),
        ]

        if translated_language:
            raw_params.append(("translatedLanguage[]", translated_language))
        if order:
            for k, v in order.items():
                raw_params.append((f"order[{k}]", v))

        params = self._build_params(raw_params)

        return await self._request_json(f"/manga/{manga_id}/feed", params)

    async def search_manga(self, title: str) -> Dict[str, Any]:
        """Поиск манги по названию"""
        return await self.get_manga_list(
            limit=25,
            title=title,
            content_rating=["safe"],
        )

    async def get_top_manga(self, limit: int = 25) -> Dict[str, Any]:
        """Получить топ манги по популярности"""
        return await self.get_manga_list(
            limit=limit,
            order={"followedCount": "desc"},
            content_rating=["safe"],
            include_cover_gallery=True,
        )

    async def get_recent_manga(self, limit: int = 25) -> Dict[str, Any]:
        """Получить недавно добавленную мангу"""
        return await self.get_manga_list(
            limit=limit,
            order={"createdAt": "desc"},
            content_rating=["safe"],
            include_cover_gallery=True,
        )

    async def get_chapter_pages(self, chapter_id: str) -> Dict[str, Any]:
        """Получить URL сервера и список файлов страниц главы (MangaDex at-home)"""
        # Versioned key avoids reusing entries written with the former 15-minute TTL.
        cache_key = f"mangadex:at-home:v2:{chapter_id}"
        # The hit stays outside the task below: a warm chapter never touches
        # the dict, and what joins a lookup in flight takes its payload rather
        # than going back to a Redis that just said no.
        cached = await self._cache_get_json(cache_key)
        if cached is not None:
            return cached

        return await self._at_home.run(
            cache_key, lambda: self._fetch_at_home(chapter_id, cache_key)
        )

    async def _fetch_at_home(self, chapter_id: str, cache_key: str) -> Dict[str, Any]:
        data = await self._request_json(f"/at-home/server/{chapter_id}")
        await self._cache_set(
            cache_key, json.dumps(data), ttl=min(self.cache_ttl, AT_HOME_CACHE_TTL)
        )
        return data

    async def close(self):
        if self._http_client:
            await self._http_client.aclose()
            self._http_client = None
        if self._redis:
            await self._redis.aclose()
            self._redis = None


# Singleton
mangadex_service = MangaDexService()
