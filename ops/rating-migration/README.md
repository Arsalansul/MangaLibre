# Перенос исходных рейтингов на production

Миграция переносит результаты уже завершённого локального опроса источников по
внутреннему `titles.id`. Она не обращается к MangaDex или MWX и не изменяет
`user_ratings` на production. После импорта итоговые `rating` и `rating_count`
пересчитываются из перенесённой отправной точки и голосов, уже поставленных
пользователями production.

## 1. Экспорт на локальной машине

Из корня проекта:

```powershell
New-Item -ItemType Directory -Force migration\rating-seeds | Out-Null
$csv = docker compose exec -T db psql -U webmanga -d webmanga -c "COPY (SELECT id AS title_id, rating_seed, rating_seed_count, rating_seed_source, rating_seed_source_url, rating_seed_checked_at FROM titles WHERE rating_seed_checked_at IS NOT NULL ORDER BY id) TO STDOUT WITH (FORMAT csv, HEADER true)"
$utf8 = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllLines((Join-Path (Get-Location) 'migration\rating-seeds\rating-seeds.csv'), [string[]]$csv, $utf8)
Get-FileHash migration\rating-seeds\rating-seeds.csv -Algorithm SHA256
```

Запись через `System.IO.File` работает как в Windows PowerShell 5.1, так и в
PowerShell 7 и не добавляет BOM в начало CSV.

Перед копированием CSV первая строка должна быть заголовком `title_id,...`, а
число последующих строк должно совпадать с числом проверенных тайтлов.

## 2. Копирование на production

С локальной машины:

```powershell
scp migration/rating-seeds/rating-seeds.csv root@SERVER:/opt/mangalibre/MangaLibre/migration/rating-seeds.csv
```

Замените `SERVER` адресом production-сервера. SQL-файл приезжает на сервер с
коммитом; CSV намеренно не хранится в Git.

## 3. Применение на production

После обновления кода, из `/opt/mangalibre/MangaLibre`:

```bash
DB_CONTAINER="$(docker compose -f docker-compose.yml -f docker-compose.prod.yml ps -q db)"
docker cp migration/rating-seeds.csv "$DB_CONTAINER:/tmp/rating-seeds.csv"
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  psql -v ON_ERROR_STOP=1 -U webmanga -d webmanga \
  < ops/rating-migration/apply.sql
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
  rm -f /tmp/rating-seeds.csv
```

В конце `apply.sql` печатает четыре числа: загружено строк, рейтинги найдены,
рейтинг у источника отсутствовал, тайтл отсутствует на production. Вся операция
выполняется в одной транзакции; при ошибке PostgreSQL откатывает изменения.

Повторное применение безопасно: исходные поля заменяются теми же значениями, а
агрегат каждый раз заново считается вместе с актуальными production-голосами.
