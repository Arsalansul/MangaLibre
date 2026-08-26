# WebManga — Клон MangaBuff

Веб-приложение для чтения манги, манхвы и маньхуа онлайн.

## Технологии

- **Frontend:** Next.js 14 (App Router) + React + TypeScript + TailwindCSS
- **Backend:** Python FastAPI + SQLAlchemy (async) + Alembic
- **Database:** PostgreSQL
- **Cache:** Redis
- **Контент:** [MangaDex API](https://api.mangadex.org/docs/) — открытый API манги

## Структура

```
WebManga/
├── frontend/          # Next.js фронтенд
│   ├── src/
│   │   ├── app/       # Страницы (App Router)
│   │   ├── components/# UI-компоненты
│   │   ├── lib/       # API-клиент, утилиты
│   │   └── types/     # TypeScript типы
│   ├── Dockerfile
│   └── package.json
│
├── backend/           # FastAPI бэкенд
│   ├── app/
│   │   ├── api/       # REST роуты
│   │   │   ├── catalog.py     # Каталог, поиск, тайтлы
│   │   │   ├── users.py       # Регистрация, логин, профиль
│   │   │   ├── library.py     # Библиотека пользователя, прогресс
│   │   │   ├── ratings.py     # Оценки тайтлов
│   │   │   ├── social.py      # Комментарии, лента, топ
│   │   │   └── admin.py       # Синхронизация с MangaDex
│   │   ├── services/  # Бизнес-логика
│   │   │   ├── mangadex_service.py  # Интеграция с MangaDex API
│   │   │   └── sync_service.py      # Синхронизация в БД
│   │   ├── models/    # SQLAlchemy модели
│   │   ├── schemas/   # Pydantic схемы
│   │   ├── core/      # Конфиг, безопасность, auth
│   │   └── database/  # Подключение к БД
│   ├── alembic/       # Миграции
│   ├── Dockerfile
│   └── requirements.txt
│
├── nginx/             # Reverse proxy
├── docker-compose.yml
└── .env.example
```

## Запуск через Docker

```bash
cp .env.example .env
docker-compose up --build
```

- Frontend: http://localhost:3000
- Backend API: http://localhost:8000/api/docs
- Nginx: http://localhost

## Локальный запуск (разработка)

### Backend

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate    # Windows
# source .venv/bin/activate  # Linux/Mac
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

## Источник контента

Контент берётся из **MangaDex API** — открытого и бесплатного API:
- База: https://api.mangadex.org
- Документация: https://api.mangadex.org/docs/
- Обложки: https://uploads.mangadex.org/covers/

Синхронизация:
1. Админ вызывает `POST /api/admin/sync/popular` — популярные тайтлы
2. Админ вызывает `POST /api/admin/sync/recent` — новые тайтлы
3. Админ вызывает `POST /api/admin/sync/{mangadex_id}/chapters?title_id=X` — главы

## API эндпоинты

| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/api/health` | Health check |
| POST | `/api/users/register` | Регистрация |
| POST | `/api/users/login` | Вход |
| GET | `/api/users/me` | Текущий пользователь |
| GET | `/api/catalog` | Каталог (пагинация, фильтры) |
| GET | `/api/catalog/popular` | Популярное |
| GET | `/api/catalog/new` | Новинки |
| GET | `/api/catalog/{id}` | Страница тайтла |
| GET | `/api/catalog/{id}/chapters` | Главы тайтла |
| GET | `/api/catalog/mangadex/search?q=` | Поиск через MangaDex |
| GET | `/api/library` | Библиотека пользователя |
| POST | `/api/library` | Добавить в библиотеку |
| POST | `/api/library/progress/{chapter_id}` | Отметить главу прочитанной |
| POST | `/api/ratings/{title_id}` | Оценить тайтл |
| GET | `/api/social/titles/{id}/comments` | Комментарии |
| GET | `/api/social/feed` | Лента обновлений |
| GET | `/api/social/top-users` | Топ пользователей |
| POST | `/api/admin/sync/popular` | Синхронизация (админ) |
