# Восстановление жанров MWX

## Автоматический проход (рекомендуется после проверки первой партии)

Требуется уже установленный backend с исправлением `fe7e105` и проверенная
резервная копия из инструкции ниже. Новый runner запускается отдельным процессом
на том же образе, с подключённым файлом скрипта: пересборка backend не нужна.
Сначала отправить новый коммит в origin, затем на сервере:

```bash
cd /opt/mangalibre/MangaLibre
git pull --ff-only
install -d -m 700 /opt/mangalibre/genre-repair-state
docker compose -f docker-compose.yml -f docker-compose.prod.yml run -d --no-deps \
  --name mangalibre-genre-repair \
  -v /opt/mangalibre/MangaLibre/backend/app/scripts/repair_mwx_genres_auto.py:/app/app/scripts/repair_mwx_genres_auto.py:ro \
  -v /opt/mangalibre/genre-repair-state:/repair-state \
  backend python -u -m app.scripts.repair_mwx_genres_auto \
  --source all --state /repair-state/progress.json --batch-size 100 --write
```

Команда проходит четыре источника последовательно, начиная с нулевого курсора;
тайтлы с уже сохранёнными жанрами автоматически исключаются. Это позволяет не
угадывать, какая из ручных партий уже записана. Отдельные ошибки сохраняются в
`/opt/mangalibre/genre-repair-state/progress.json`, проход продолжается.
Повторная обработка ошибок после завершения — через старую адресную команду
с `--title-id`; автоматически повторять их бесконечно runner не будет.

```bash
docker logs -f --tail 30 mangalibre-genre-repair
```

Ctrl+C прекращает только просмотр лога. SSH можно закрыть. Контейнер намеренно
не удаляется автоматически: его результат и лог остаются доступны.
Итог `complete: true` означает завершение прохода, но не отсутствие ошибок;
смотреть также поле `errors`. Состояние контейнера:

```bash
docker inspect --format '{{.State.Status}} exit={{.State.ExitCode}}' mangalibre-genre-repair
```

При 5 ошибках подряд, 10 ошибках среди последних 20 тайтлов одного источника,
HTTP 429 runner сохраняет `stopped` и выходит с кодом 2.
Ответы HTTP 404/410 сохраняются в отчёте, но не учитываются в порогах остановки:
отсутствие отдельных страниц само по себе не означает недоступность источника.
Если новые данные исключают тайтл из публичного каталога, жанры сохраняются,
тайтл отправляется в карантин, а проход продолжается. При остановке проверить причину и после её устранения
возобновить **остановленный** контейнер с сохранённого места:

```bash
docker start mangalibre-genre-repair
```

Для ручной остановки: `docker stop -t 60 mangalibre-genre-repair`.
После прерывания прогресс сохраняется; уже закоммиченная запись при повторе
будет пропущена даже при прерывании между commit и сохранением курсора.
Не удалять файл состояния и не запускать второй runner с другим файлом параллельно.
Блокировка защищает от одновременного запуска с одним и тем же файлом состояния.
Без `--write` доступен автоматический предпросмотр, но для него нужен отдельный
файл состояния: менять режим существующего checkpoint запрещено.

Исправление касается MangaPoisk, MangaRawClub, UniComics и WeebCentral.
YaoiPoisk остаётся включённым; Hentai2Read не включается в восстановление.
Команды ниже выполняются в shell сервера, не внутри psql (`\q` для выхода).
Сначала коммит должен попасть в удалённую ветку master. Создание локального
коммита само по себе этого не делает.

## Подготовка и выкладка

Следовать также `docs/deploy.html`. Пересобирается только backend.

```bash
cd /opt/mangalibre/MangaLibre
dc() { docker compose -f docker-compose.yml -f docker-compose.prod.yml "$@"; }
git status --short
git rev-parse HEAD
dc exec -T db psql -U webmanga -d webmanga -c \
  "SELECT observed->>'measured_at' FROM canary_snapshots WHERE signal='releases.orphaned';"
```

Сохранить старый SHA для отката. Рабочее дерево должно быть чистым.
Отметка канарейки должна быть новее предыдущего выката; если её нет,
дождаться прохода на старом исправном образе (обычно 15 минут).

Создать и проверить резервную копию перед выкладкой и записью жанров:

```bash
umask 077
mkdir -p /opt/backups/mangalibre
backup="/opt/backups/mangalibre/before-genres-$(date +%Y%m%d-%H%M%S).dump"
dc exec -T db pg_dump -U webmanga -d webmanga -Fc > "$backup"
test -s "$backup"
dc exec -T db pg_restore --list < "$backup" > /dev/null
```

Продолжать только после успешных команд. Затем:

```bash
git pull --ff-only
git log -1 --oneline
dc config --quiet
dc up -d --no-deps --build backend
dc ps backend
dc exec -T backend python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/health').read().decode())"
```

Проверить ожидаемый коммит, healthy-состояние, уведомление о старте и публичный
`/api/health` на домене сайта. При проблемах не запускать восстановление данных.
Не записывать новую canary baseline после непроверенной выкладки.

## Предпросмотр и восстановление данных

Команда выбирает только публичные тайтлы без единой связи `title_genres`,
получает свежие метаданные через провайдер и разрешает названия существующим
словарём. Никаких новых жанров из неизвестных строк не создаётся.
По умолчанию изменения откатываются. `--write` фиксирует каждый тайтл отдельно.
Главы, релизы, идентификаторы источников, названия и описания не изменяются.
Рейтинг и модерация пересчитываются по новым сведениям: тайтл может стать скрытым.
`public_after: false` в предпросмотре позволяет это увидеть заранее.

Начать с одного источника и 20 записей:

```bash
dc exec -T backend python -m app.scripts.repair_missing_mwx_genres \
  --source mwx-mangapoisk --limit 20 --after-id 0
```

`restored` означает найденные связи (в предпросмотре ещё не сохранённые).
`no_known_genres` — источник не дал пригодных для словаря жанров.
При ошибках выводятся ID и тип исключения, завершающий код ненулевой.
Проверив результат, выполнить ту же партию с записью:

```bash
dc exec -T backend python -m app.scripts.repair_missing_mwx_genres \
  --source mwx-mangapoisk --limit 20 --after-id 0 --write
```

Следующую партию начинать с `--after-id N`, где N — `last_mapping_id` из
результата **записывающего** запуска. Повторять предпросмотр и запись до
`processed: 0`. Так пустые страницы не зацикливают начало очереди.
При ошибке не терять её `title_id`: повторить отдельно с
`--source ИСТОЧНИК --title-id ID` (сначала без `--write`, затем с ним).
Успешные записи при повторе пропускаются. Не запускать несколько партий параллельно.
Предпросмотр и запись повторно читают источник: при изменении сайта или базы
между запусками результаты могут отличаться.

Затем повторить с курсором 0 для каждого источника:

- `mwx-mangarawclub`
- `mwx-unicomics`
- `mwx-weebcentral`

Можно увеличить `--limit` до 100 после проверки первых партий (максимум 500).
Между тайтлами выдерживается пауза в одну секунду, действуют лимиты провайдера.
Не использовать `refresh_mwx_title`: эта старая команда обновляет главы.

## Проверка результата и откат

Снять этот отчёт до и после восстановления, чтобы сравнить результат:

```bash
dc exec -T db psql -U webmanga -d webmanga -c "
SELECT m.source_key, COUNT(*) AS public_without_genres
FROM source_title_mappings m JOIN titles t ON t.id=m.title_id
WHERE m.source_key IN ('mwx-mangapoisk','mwx-mangarawclub','mwx-unicomics','mwx-weebcentral')
  AND t.content_rating IN ('safe','mature') AND t.moderation_status='public'
  AND NOT EXISTS (SELECT 1 FROM title_genres tg WHERE tg.title_id=t.id)
GROUP BY m.source_key ORDER BY m.source_key;"
```

Сумма по источникам не равна числу уникальных тайтлов. Ноль не гарантирован:
часть страниц не содержит жанров, часть названий отсутствует в словаре.
Проверить карточки восстановленных ID и фильтры каталога; кеш может обновляться
с задержкой. Уменьшение счётчика может также означать скрытие тайтла модерацией —
для различения смотреть `added` и `public_after` в результате команды.

При непредвиденном результате остановить партии. Откат к сохранённому SHA и
пересборка backend откатывают только код, а не уже сохранённые связи жанров.
Для данных использовать проверенный дамп: сначала восстановить его в отдельную
базу и подготовить адресный откат по выведенным ID. Не заменять рабочую базу
целиком без отдельного плана — это затронет изменения пользователей после дампа.
