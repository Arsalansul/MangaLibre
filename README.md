# MangaLibre

Full-stack приложение для каталога и чтения манги, манхвы и маньхуа. Метаданные, главы и страницы поступают из [MangaDex API](https://api.mangadex.org/docs/), а каталог хранится локально в PostgreSQL.

## Стек и архитектура

- Frontend: Next.js 14 (App Router), React, TypeScript, Tailwind CSS, Axios, Zustand.
- Backend: FastAPI, async SQLAlchemy, Pydantic, JWT, APScheduler.
- Данные: PostgreSQL 16.
- Кеш внешних запросов: Redis 7.
- Входная точка Docker-стека: Nginx.

Backend импортирует метаданные тайтлов в PostgreSQL, поэтому каталог и основной поиск работают по локальной базе. При открытии списка глав он обновляет поддерживаемые языки через активный провайдер. Сейчас зарегистрирован `MangaDexChapterProvider`; страницы выбранной главы запрашиваются у MangaDex At-Home. Ответы внешнего API кешируются в Redis; при недоступности Redis запросы продолжают работать напрямую.

## Провайдеры глав

Работа со списками глав и страницами отделена от MangaDex типизированным
контрактом `ChapterProvider`. Провайдер объявляет поддерживаемые языки и
возможности: наличие страниц, разрешение встраивания и проксирования, а также
metadata-only режим. `ChapterProviderRegistry` разрешает реализацию по ключу,
заданному в `CHAPTER_PROVIDER`.

```dotenv
CHAPTER_PROVIDER=mangadex
```

Новый источник добавляется отдельным адаптером в
`backend/app/services/chapter_providers/` и регистрируется в пакете. Он должен
возвращать нейтральные `SourceChapter`, `ChapterBatch` и `ChapterPages`, не
пропуская собственный JSON в синхронизацию. Это удерживает особенности API,
лимиты и правила каждого источника внутри его адаптера.

Переход на несколько источников выполняется через безопасный dual-write. Старые
поля и таблица `chapters` пока обслуживают публичные маршруты, прогресс чтения и
комментарии. Параллельно синхронизация заполняет `SourceTitleMapping`,
`LogicalChapter` и `SourceRelease`: одна логическая глава объединяет переводы и
релизы разных провайдеров, не смешивая их идентификаторы и доступность. После
проверки наполнения reader можно будет переключить на новую модель отдельно.

Вторым экспериментальным адаптером зарегистрирован `mangapdf`. Его публичный
read-only API заявляет поддержку сторонних web-reader'ов, однако происхождение
прав на каталог в документации не раскрыто, поэтому автоматический fallback для
пользователей не включён. Администратор сначала ищет кандидата и подтверждает
сопоставление; синхронизация этого источника пишет только в новую модель и не
подменяет legacy MangaDex-ID.

## Быстрый запуск через Docker

Требуются Docker с Compose и доступ к `api.mangadex.org` / `uploads.mangadex.org`.

```bash
cp .env.example .env
docker compose up --build
```

В PowerShell вместо первой команды:

```powershell
Copy-Item .env.example .env
```

Перед публичным развёртыванием обязательно замените `SECRET_KEY` в `.env`.

После запуска доступны:

- приложение через Nginx: <http://localhost>;
- backend и Swagger UI: <http://localhost:8000> и <http://localhost:8000/api/docs>;
- health check: <http://localhost:8000/api/health>.

Backend-контейнер сначала выполняет `python init_db.py`: создаёт таблицы и добавляет базовые жанры. После запуска Uvicorn полный импорт MangaDex начинается фоновой задачей, поэтому health/API доступны во время заполнения каталога.

```bash
docker compose logs -f backend
docker compose ps
docker compose down
```

Данные PostgreSQL и Redis сохраняются в volumes `postgres_data` и `redis_data`; обычный `docker compose down` их не удаляет.

## Локальная разработка

Проще всего оставить инфраструктуру в Docker:

```bash
docker compose up -d db redis
```

### Backend

Из каталога `backend`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:DATABASE_URL = "postgresql+asyncpg://webmanga:webmanga_secret@localhost:5432/webmanga"
$env:REDIS_URL = "redis://localhost:6379"
$env:SECRET_KEY = "development-only-secret"
python init_db.py
uvicorn app.main:app --reload --port 8000
```

Для Linux/macOS используйте `source .venv/bin/activate` и `export NAME=value`. Значения `DATABASE_URL` и `REDIS_URL` по умолчанию содержат Docker DNS-имена `db` и `redis`, поэтому при запуске backend на хосте их нужно переопределить.

### Frontend

Из каталога `frontend`:

```bash
npm ci
npm run dev
```

Frontend использует `NEXT_PUBLIC_API_URL` для браузера и `API_URL_INTERNAL` для SSR. Значения по умолчанию подходят для локального запуска (`http://localhost:8000`), а Compose задаёт внутренний SSR-адрес `http://backend:8000`.

```bash
npm run type-check
npm run lint
npm run build
```

## Поиск и каталог

- `/catalog` показывает локальный каталог с хотя бы одной главой, доступной текущей сборке, поддерживает фильтры по типу, статусу и языку доступных глав, сортировку и дозагрузку при прокрутке. Тайтлы, импортированные только как метаданные, остаются доступны по прямой ссылке, но не попадают в каталог, главную и sitemap до появления читаемой главы.
- Поле поиска в шапке ведёт на `/search?q=...`.
- `/search` ищет по основному и альтернативным названиям в PostgreSQL.
- На странице поиска доступны фильтр типа (`manga`, `manhwa`, `manhua`) и постраничная навигация; новый запрос или смена типа начинает выдачу с первой страницы.
- Внешний поиск MangaDex существует как API-возможность, но основной пользовательский поиск показывает только импортированные тайтлы.

Пример локального поиска:

```text
GET /api/search/?q=berserk&type=manga&page=1&page_size=24
```

Дополнительные параметры: `year` и `genre`. Параметр `q` обязателен и не может быть пустым.

## Синхронизация MangaDex

APScheduler создаёт следующие задачи:

- полная идемпотентная синхронизация при каждом старте (она продолжает заполнять и непустой каталог);
- полная синхронизация каждые 12 часов;
- популярные и новые тайтлы каждые 3 часа.

Обычный metadata-sync сохраняет `availableTranslatedLanguages` MangaDex в
`titles.available_chapter_languages`. Поэтому фильтр `chapter_language`
охватывает весь импортированный каталог без предварительной загрузки полных
списков глав. После добавления этого поля существующие записи заполняются
следующим полным проходом (при старте или по admin endpoint); сами главы
по-прежнему загружаются лениво при открытии тайтла.

Фильтр `min_chapters` использует `lastChapter` MangaDex как предварительную
оценку для ещё не открывавшихся тайтлов. После синхронизации списка глав оценка
заменяется точным количеством уникальных номеров по каждому языку. При выбранном
`chapter_language` учитывается только этот перевод; без языка используется
максимальный языковой счётчик, а не сумма одинаковых глав разных переводов.

`init_db.py` не загружает MangaDex и не ограничивает импорт числом страниц. Полная синхронизация импортирует метаданные без предварительного запроса глав, сохраняет страницу MangaDex одной транзакцией и использует `createdAtSince` как курсор вместо глубоких offset. Пустая страница повторяется дважды; не продвигающийся курсор и ограничения MangaDex завершают проход безопасно.

| Метод | Endpoint | Доступ | Назначение |
|---|---|---|---|
| POST | `/api/admin/sync/popular?limit=50` | admin JWT | Популярные тайтлы |
| POST | `/api/admin/sync/recent?limit=50` | admin JWT | Новые тайтлы |
| POST | `/api/admin/sync/full-catalog?limit_per_page=100&max_pages=10` | admin JWT | Полный/ограниченный проход |
| POST | `/api/admin/sync/titles/{title_id}/chapters?provider=mangapdf` | admin JWT | Главы локального тайтла через выбранный/активный источник |
| GET | `/api/admin/chapter-providers` | admin JWT | Активный провайдер и его возможности |
| GET | `/api/admin/chapter-providers/{provider}/titles/{title_id}/candidates` | admin JWT | Кандидаты для сопоставления тайтла |
| PUT | `/api/admin/chapter-providers/{provider}/titles/{title_id}/mapping` | admin JWT | Подтвердить `source_title_id` из JSON-тела |

`max_pages` удобен для пробного импорта, а `limit_per_page` должен быть от 1 до 100.

Внутренний экран сопоставления доступен по `/admin/sources` и показывается в
шапке только пользователю с `is_admin=true`.

Варианты этих ручек без аутентификации (`/sync/popular/no-auth` и другие) удалены: они меняли базу и обращались к MangaDex без всякой проверки. Ту же чистку пережил `POST /api/catalog/{title_id}/chapters/sync` — он лежал не в `admin.py` и назывался иначе — и удалён теперь: анонимный вызов открывал запись в базе и держал соединение из пула всё время обхода источника. Синхронизацию запускает админ через JWT либо планировщик внутри backend.

## Redis

```dotenv
REDIS_URL=redis://redis:6379
MANGADEX_CACHE_TTL=3600
PAGE_LIST_CACHE_TTL=600
```

В Redis лежат ответы внешнего MangaDex API, списки страниц глав и одноразово
восстанавливаемые персональные полки. Предпочтения, оценки, библиотека и
отрицательная обратная связь всегда остаются в PostgreSQL. Ключ рекомендаций
включает `user_id`, язык и `recommendation_profile_version`; после изменения
вкуса версия увеличивается, поэтому старый ключ перестаёт читаться и сам
истекает. TTL задаётся `RECOMMENDATIONS_CACHE_TTL` (по умолчанию 1800 секунд).
Ответ персональной полки имеет `Cache-Control: private, no-store`: браузер не
должен возвращать старую выдачу после feedback, тогда как Redis по-прежнему
снимает вычислительную нагрузку с backend.

Кеш MangaDex API хранит только публичные ответы. Ключ включает
endpoint и все параметры запроса. Списки, поиск и метаданные используют
`MANGADEX_CACHE_TTL` (по умолчанию 3600 секунд). Feed глав не кешируется:
PostgreSQL уже хранит последний успешный снимок, а refresh всегда обращается к
MangaDex. Временный адрес At-Home кешируется не более 60 секунд. При
недоступности MangaDex интерфейс получает главы, сохранённые в PostgreSQL.

Список страниц главы кешируется отдельно (`app/services/page_cache.py`), для
любого провайдера, а не только MangaDex: ключ — `webmanga:pages:<источник>:<id
главы>`, в значении несколько сотен байт URL, самих картинок в Redis нет. TTL
задаёт `PAGE_LIST_CACHE_TTL` (600 секунд) и он ограничен сверху временем жизни
ссылок внутри списка: адрес MangaDex At-Home живёт около 15 минут, поэтому кеш
обязан протухать раньше своего содержимого. Пустой ответ источника не
кешируется — иначе один неудачный парсинг закрыл бы главу на весь TTL.

Токены, пользовательскую библиотеку, прогресс чтения, оценки, комментарии и
ответы локальной БД кешировать общим ключом нельзя: они зависят от пользователя
или изменяются транзакционно. Redis-lock синхронизации — механизм координации
реплик, а не кеш данных. Ошибки Redis журналируются и не прерывают прямое
обращение к MangaDex.

## Подтверждение юридических документов

Принятие пользовательского соглашения и согласие на обработку персональных
данных записываются раздельно в `user_document_acceptances`: для каждой записи
сохраняются тип документа, его версия и серверное время. История append-only,
поэтому смена версии требует нового подтверждения и не уничтожает прежнюю
запись. IP-адрес и User-Agent для этого не сохраняются.

Если у аккаунта нет принятия текущих версий, обычный access/refresh token не
выдаётся. После проверки логина и пароля backend создаёт короткоживущий
одноразовый consent challenge; только его успешное подтверждение записывает обе
версии, отзывает прежние refresh-сессии и открывает новую сессию. Те же проверки
стоят на существующих access/refresh-токенах, поэтому старый аккаунт нельзя
использовать в обход повторного подтверждения. Таблицы создаются повторяемым
`create_all()` в `backend/init_db.py`; существующим пользователям принятие
автоматически не проставляется.

## Персональные рекомендации

После регистрации читателю предлагается пропускаемый двухшаговый опрос: сначала
не менее трёх широких жанров, затем необязательные темы и теги. Сохранённый выбор
доступен повторно по `/onboarding/recommendations`; существующие аккаунты после
обновления не отправляются в onboarding принудительно.

`GET /api/recommendations/for-me` строит объяснимую полку из локальных
данных. Явные предпочтения имеют наибольший вес, затем учитываются избранное,
высокие оценки и статусы `reading`/`completed`. Уже известные читателю тайтлы,
отклонённые рекомендации, adult-контент, карточки без обложки и произведения без
доступных переводов исключаются. Выдача начинается с индексированного поиска по
`title_genres (genre_id, title_id)`, ограничивает пул кандидатов и только затем
ранжирует его; весь каталог в память не загружается.

Каждая карточка объясняет рекомендацию совпавшими жанрами или темами. Действие
«Не интересно» записывается в `user_recommendation_feedback` и сразу меняет
версию профиля. Один скрытый тайтл даёт лишь слабый отрицательный сигнал, а
повторные отказы от произведений с похожим полным набором жанров и тегов
постепенно опускают такой кластер в выдаче, а после трёх почти идентичных отказов
скрывают его. Отдельные жанры при этом не получают глобальный штраф: выбранное
пользователем «Фэнтези» продолжает работать для других сочетаний. Это первая
content-based версия: collaborative filtering и внешние рекомендательные API
намеренно не используются, пока собственных обезличенных взаимодействий
недостаточно для честного сигнала.

| Метод | Endpoint | Назначение |
|---|---|---|
| GET/PUT | `/api/recommendations/preferences` | Читать или заменить явные предпочтения |
| GET | `/api/recommendations/for-me?language=ru&limit=8` | Получить личную полку |
| PUT | `/api/recommendations/feedback/{title_id}` | Больше не рекомендовать тайтл |

## Либры

Либры — внутренняя награда MangaLibre, не связанная с доступом к главам. Первый
этап начисляет по `LIBRA_READING_REWARD_AMOUNT` единиц за первое фактическое
завершение логической главы, но не за её открытие. Дневной предел
`LIBRA_DAILY_REWARD_LIMIT` считается по UTC. Исторический прогресс до
`LIBRA_REWARDS_STARTED_AT` не конвертируется в баланс и при первой попытке
фиксируется как неначисляемое завершение.

Баланс разделён на `earned`, `purchased` и `bonus`, хотя на первом этапе записи
появляются только в `earned`. PostgreSQL хранит append-only операции, проводки,
проекцию баланса и результат каждой заявки; Redis в расчётах не участвует.
Повторное чтение, другой перевод той же логической главы и повторный HTTP-запрос
не начисляют награду второй раз. Достигнутая после дневного лимита глава также
фиксируется без награды и не может быть отложена до следующего дня.

Выдача по умолчанию выключена. Для локальной проверки задайте
`LIBRA_REWARDS_ENABLED=true` и UTC-момент запуска в
`LIBRA_REWARDS_STARTED_AT`; отключение сохраняет существующие балансы и
историю, прекращает начисления и не создаёт пустые кошельки.

| Метод | Endpoint | Назначение |
|---|---|---|
| GET | `/api/wallet` | Баланс, категории и дневной предел |
| GET | `/api/wallet/transactions` | История операций пользователя |
| POST | `/api/wallet/reading-rewards/{logical_chapter_id}` | Идемпотентно зафиксировать завершение главы |

```bash
docker compose exec redis redis-cli ping
docker compose exec redis redis-cli --scan --pattern 'mangadex:*'
docker compose exec redis redis-cli --scan --pattern 'webmanga:pages:*'
```

Фоновые задания защищены распределённым Redis-lock: одновременно полный импорт
выполняет только одна реплика. При отказе Redis lock работает в fail-open режиме,
чтобы каталог не переставал обновляться полностью.

## Тесты

Backend-тесты используют `pytest`, `pytest-asyncio`, SQLite и моки, поэтому им не нужны работающие PostgreSQL, Redis или MangaDex. Тестовые зависимости хранятся в `backend/requirements-dev.txt` и устанавливаются только в Docker target `test`, поэтому production-образ backend не увеличивается.

Запуск в изолированном Docker-окружении (профиль не публикует порты и не подключает production-хранилища):

```bash
docker compose --profile test build backend-test
docker compose --profile test run --rm backend-test
```

Исходники копируются в образ при сборке, поэтому после изменений кода запускайте с `--build`:

```bash
docker compose --profile test run --rm --build backend-test
```

Локальный запуск через Python:

```bash
cd backend
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Проверяются формат параметров MangaDex, кеш-hit и повреждённый кеш, retry/cursor-поведение полной синхронизации, metadata-only импорт, извлечение метаданных, обложек и авторов.

## Основные API

| Группа | Endpoints |
|---|---|
| Система | `GET /api/health`, `/api/docs`, `/api/redoc` |
| Пользователи | `POST /api/users/register`, `POST /api/users/login`, `GET/PUT /api/users/me`, `POST /api/users/refresh` |
| Каталог | `GET /api/catalog/`, `/popular`, `/new`, `/{id}`, `/{id}/chapters`, `/chapter/{mangadex_id}/pages` |
| Поиск | `GET /api/search/`, `GET /api/search/mangadex` |
| Библиотека | `GET/POST /api/library/`, `PUT/DELETE /api/library/{id}`, endpoints прогресса |
| Рейтинги | `POST/GET /api/ratings/{title_id}`, `GET /api/ratings/user/{title_id}` |
| Социальное | комментарии тайтла, `/api/social/feed`, `/top-users`, `/active-readers` |
| Картинки | `GET /api/covers/mangadex/{manga_id}/{file_name}`, `GET /api/mwx/covers/{title_id}`, `GET /api/nyora/...` |

Точные схемы параметров и ответов доступны в Swagger UI.

## Структура

```text
MangaLibre/
├── backend/
│   ├── app/api/        # HTTP-маршруты
│   ├── app/core/       # конфигурация, JWT и зависимости
│   ├── app/models/     # SQLAlchemy-модели
│   ├── app/schemas/    # Pydantic-схемы
│   ├── app/services/   # MangaDex-клиент и синхронизация
│   ├── alembic/        # история миграций, не применяется (см. init_db.py)
│   └── tests/          # backend unit-тесты
├── frontend/src/       # App Router, компоненты, API-клиент, типы
├── nginx/templates/       # dev-конфиг nginx (envsubst-шаблон)
├── nginx/templates-prod/  # prod-конфиг: TLS, редиректы, ACME
├── nginx/includes/        # общие location-блоки для обоих
├── docker-compose.yml
├── docker-compose.prod.yml
├── docs/deploy.html       # чек-лист выката
├── docs/tech-debt.md      # что осталось починить, и что чинить не надо
└── .env.example
```

## Эксплуатационные особенности

- Схему создаёт `backend/init_db.py`: он запускается при каждом старте backend и состоит из `Base.metadata.create_all()` плюс идемпотентных `ALTER TABLE ... IF NOT EXISTS` и точечных backfill'ов. Новое изменение схемы добавляется туда, и оно обязано быть безопасным при повторном запуске.
- Alembic выведен из эксплуатации: ревизии остались как история, `alembic/env.py` намеренно отказывается запускаться. Миграции остановились на `d47b1c9e3f28`, и `alembic upgrade head` на живой базе попытался бы добавить уже существующие столбцы.
- Обложки MangaDex отдаются через свой хост: `/api/covers/mangadex/{manga_id}/{file_name}` (`app/api/covers.py`), nginx кеширует их на 30 дней. Прокси узкий: `manga_id` обязан быть UUID, имя файла — совпадать с форматом MangaDex, хост берётся из настройки. Выключается одним `PROXY_MANGADEX_COVERS=False`, база при этом не меняется.
- Origin картинок нигде не хранится в БД, он подставляется на чтении (`app/services/cover_urls.py`). Поэтому смена домена не требует UPDATE по таблице `titles`.
- Клиент повторяет сетевые ошибки, HTTP 408/425/429 и 5xx до трёх раз, учитывая `Retry-After`.
- Импорт MangaDex не заполняет локальный рейтинг внешней статистикой.
- Для чтения доступны главы с реальными страницами MangaDex; внешние главы без страниц пропускаются.
- Публикация портов ограничена `127.0.0.1`; prod-overlay убирает её полностью, снаружи остаётся только nginx.
- При `ENVIRONMENT=production` backend отказывается стартовать, если остались dev-значения `SECRET_KEY`, пароля БД, `NYORA_IMAGE_PUBLIC_URL` или `CORS_ORIGINS`, и закрывает `/api/docs`.

## Выкат на production

Подробный чек-лист с обоснованиями — в [`docs/deploy.html`](docs/deploy.html). Кратко:

```bash
cp .env.example .env          # заполнить блоки 1 и 2
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Сертификат нужно выпустить один раз до первого запуска: nginx не поднимется,
если файла в `certbot/conf/live/<домен>/` ещё нет.

```bash
docker run --rm -p 80:80 \
  -v "$PWD/certbot/conf:/etc/letsencrypt" \
  certbot/certbot certonly --standalone -d example.org -d www.example.org
```

Дальше продление идёт само: контейнер `certbot` в overlay просыпается дважды в
сутки, а nginx достаточно перезапускать по расписанию, чтобы он подхватил новый
сертификат.

`NEXT_PUBLIC_API_URL` вшивается в браузерный бандл на этапе `next build`, поэтому
смена домена требует пересборки frontend, а не рестарта контейнера.
