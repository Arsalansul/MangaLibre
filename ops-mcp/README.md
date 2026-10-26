# MangaLibre Ops MCP

Локальный MCP-сервер для ограниченных production-операций MangaLibre. Он
запускается на компьютере оператора через stdio и подключается к VPS обычным
`ssh`. На production отдельный MCP-процесс не устанавливается и приложение он
не нагружает, пока инструмент не вызван.

## Инструменты

- `mangalibre_status` — Git SHA/dirty state, Compose services и свободное место.
- `mangalibre_health` — публичный HTTPS `/api/health`.
- `mangalibre_logs` — последние 20–500 строк одного разрешённого сервиса.
- `mangalibre_db_report` — только именованные read-only отчёты:
  `canary_status`, `catalog_counts`, `ambiguous_queue`, `unavailable_releases`,
  `retired_chapter_diagnostics`. Последний показывает сохранённые baseline,
  settled/young, streak и до пяти затронутых тайтлов на источник за последние
  48 часов; он не принимает SQL или параметры выборки от вызывающей стороны.
- `mangalibre_moderation_queue` — постранично показывает карантин и другие
  статусы модерации: описание, возрастную категорию, причины, найденные
  фрагменты, источники и URL обложки. Поддерживает поиск по названию или ID.
- `mangalibre_moderation_decide` — допускает, блокирует, повторно проверяет или
  исправляет возрастную категорию одного уже просмотренного тайтла. Требует
  ожидаемый текущий статус, повтор ID и
  явное подтверждение, поэтому устаревшее решение не применяется молча.
- `mangalibre_deploy_preflight` — clean tree, точный SHA `origin/master`,
  fast-forward, свежая канарейка, Compose и диск.
- `mangalibre_deploy` — backup PostgreSQL и выкладка точного SHA через
  `git merge --ff-only` и production Compose.
- `mangalibre_ambiguous_queue` — постранично показывает спорные группы с
  карточками источников, актуальными оценками совпадения и возможными дублями.
- `mangalibre_ambiguous_requeue_preview` — без записи оценивает, сколько
  старых вопросов уже умеют решить текущие правила сопоставления.
- `mangalibre_ambiguous_requeue` — после явного подтверждения возвращает такие
  строки автоматическому импорту; слепые строки без описания не трогает.
- `mangalibre_ambiguous_resolve` — решает одну точную группу: привязать к ID,
  создать отдельный тайтл или пропустить.
- `mangalibre_ambiguous_merge_link` — атомарно объединяет два предложенных
  дубля и привязывает к оставшемуся тайтлу карточки одной группы.
- `mangalibre_parser_issues` и `mangalibre_parser_issue` — локально читают
  GitHub issues с меткой `parser-error` и их комментарии через GitHub App.
- `mangalibre_parser_issue_comment` — добавляет комментарий только в
  `parser-error` issue после явного подтверждения.
- `mangalibre_parser_issue_close` — закрывает только `parser-error` issue после
  явного подтверждения.

Произвольных SQL и shell-команд намеренно нет. Каждая запись в спорную очередь
проверяет точные числовые ID и принадлежность одной группе, сериализуется
отдельным production lock и по умолчанию отключена с обеих сторон. Restore,
rollback, удаление произвольных данных и изменение canary baseline не входят в
MCP.

## Доступ и секреты

Скопируйте [`ssh_config.example`](./ssh_config.example) в
`C:\Users\arsal\.ssh\config`, заменив значения `CHANGE_ME`. Приватный ключ
остаётся в системном `ssh-agent`/хранилище ОС. Не помещайте ключ, пароль БД или
GitHub App private key в репозиторий и переменные MCP.

Создайте отдельную пару ключей в PowerShell. Команда спросит passphrase — лучше
задать её, а не оставлять ключ без защиты:

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.ssh" | Out-Null
ssh-keygen -t ed25519 -a 100 -f "$env:USERPROFILE\.ssh\mangalibre_prod" -C "mangalibre-ops"
```

Получатся два файла:

- `mangalibre_prod` — приватный ключ, он остаётся только на этом компьютере;
- `mangalibre_prod.pub` — публичный ключ, его нужно добавить на VPS пользователю
  `codexagent` в `~/.ssh/authorized_keys`.

Если пользователь `codexagent` ещё не создан на VPS, сначала создайте его через
существующую административную учётную запись. Имя Linux-пользователя
регистрозависимо. После
установки публичного ключа каталог `~/.ssh` должен иметь режим `700`, а файл
`authorized_keys` — `600`, и оба должны принадлежать `codexagent`.

Добавьте приватный ключ в Windows OpenSSH agent:

```powershell
Get-Service ssh-agent | Set-Service -StartupType Automatic
Start-Service ssh-agent
ssh-add "$env:USERPROFILE\.ssh\mangalibre_prod"
```

Изменение режима и запуск `ssh-agent` могут потребовать PowerShell от имени
администратора. Сам MCP получает доступ через агент и не читает passphrase.

```sshconfig
Host mangalibre-prod
    HostName SERVER_ADDRESS
    User codexagent
    IdentityFile C:/Users/arsal/.ssh/mangalibre_prod
    IdentitiesOnly yes
```

Первое подключение выполните вручную и сверьте показанный fingerprint с VPS:

```powershell
ssh mangalibre-prod
ssh mangalibre-prod true
```

MCP использует `StrictHostKeyChecking=yes`, поэтому неизвестный или изменившийся
ключ сервера автоматически принят не будет.

## Root wrapper на VPS

`codexagent` не получает доступ к Docker socket и не владеет production-кодом.
MCP вызывает через passwordless sudo только root-owned wrapper
`/usr/local/sbin/mangalibre-ops`. Wrapper принимает фиксированный набор команд
и повторно проверяет сервисы, отчёты, SHA и разрешение deploy на стороне VPS.

Скопируйте каталог установки из PowerShell в корне локального репозитория:

```powershell
ssh mangalibre-prod 'mkdir -p ~/mangalibre-ops-install'
scp ops-mcp/server/mangalibre-ops ops-mcp/server/mangalibre-ops.conf.example ops-mcp/server/install.sh mangalibre-prod:~/mangalibre-ops-install/
```

Затем один раз из root-сессии на VPS:

```bash
cd /home/codexagent/mangalibre-ops-install
cp mangalibre-ops.conf.example mangalibre-ops.conf
nano mangalibre-ops.conf
bash install.sh
```

Установщик копирует wrapper и конфиг в root-owned системные пути, проверяет
отдельное правило `sudoers` через `visudo` и сразу запускает read-only `status`
от имени `codexagent`. В `/etc/mangalibre-ops.conf` сначала оставьте
`ALLOW_DEPLOY=false`, `ALLOW_AMBIGUOUS_MUTATIONS=false` и
`ALLOW_MODERATION_MUTATIONS=false`.

## Установка

Из каталога `ops-mcp`:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[test]"
.venv\Scripts\python -m pytest
```

Пример настройки Codex (пути и домен замените):

```toml
[mcp_servers.mangalibre_ops]
command = "E:/VibeCode/WebManga/ops-mcp/.venv/Scripts/python.exe"
args = ["-m", "mangalibre_ops_mcp.server"]

[mcp_servers.mangalibre_ops.env]
MANGALIBRE_OPS_SSH_HOST = "mangalibre-prod"
MANGALIBRE_OPS_HEALTH_URL = "https://mangalibre.com/api/health"
MANGALIBRE_OPS_REMOTE_COMMAND = "/usr/local/sbin/mangalibre-ops"
MANGALIBRE_OPS_ALLOW_DEPLOY = "false"
MANGALIBRE_OPS_ALLOW_AMBIGUOUS_MUTATIONS = "false"
MANGALIBRE_OPS_ALLOW_MODERATION_MUTATIONS = "false"
MANGALIBRE_GITHUB_REPOSITORY = "Arsalansul/MangaLibre"
MANGALIBRE_GITHUB_APP_ID = "5184169"
MANGALIBRE_GITHUB_APP_INSTALLATION_ID = "167764685"
MANGALIBRE_GITHUB_APP_PRIVATE_KEY_FILE = "D:\\keys\\mangalibre.private-key.pem"
MANGALIBRE_OPS_ALLOW_GITHUB_MUTATIONS = "false"
```

Начинайте с `MANGALIBRE_OPS_ALLOW_DEPLOY=false`. После проверки read-only
инструментов и SSH-доступа включите deploy вручную и перезапустите MCP. Для
выкладки требуется дважды передать один и тот же полный 40-символьный SHA.

Изменения спорной очереди требуют одновременно установить
`ALLOW_AMBIGUOUS_MUTATIONS=true` в root-owned конфиге VPS и
`MANGALIBRE_OPS_ALLOW_AMBIGUOUS_MUTATIONS=true` в локальном окружении MCP,
после чего перезапустить MCP. Каждый изменяющий инструмент дополнительно
требует `confirm=true`; read-only просмотр и preview доступны без флагов.

Решения по карантину требуют одновременно установить
`ALLOW_MODERATION_MUTATIONS=true` в root-owned конфиге VPS и
`MANGALIBRE_OPS_ALLOW_MODERATION_MUTATIONS=true` в локальном окружении MCP,
после чего перезапустить MCP. Перед решением сначала вызовите
`mangalibre_moderation_queue`, затем передайте увиденные `title_id` и
`moderation_status` в `mangalibre_moderation_decide`, повторите ID в
`confirm_title_id` и установите `confirm=true`. Доступны действия `approve`,
`block`, `recheck` и `set_rating`; последнее требует `content_rating`.
Произвольное редактирование тайтла через MCP не разрешено.

GitHub-инструменты работают локально и не используют SSH или production
backend. PEM-файл должен лежать вне репозитория. GitHub App должна иметь для
репозитория разрешение **Issues: read and write**. Для комментариев и закрытия
установите `MANGALIBRE_OPS_ALLOW_GITHUB_MUTATIONS=true` и перезапустите Codex;
каждый изменяющий вызов всё равно требует `confirm=true`.

После регистрации через `codex mcp add` Codex сам запускает этот stdio-процесс
в тех сессиях, где загружена конфигурация MCP, и завершает его вместе с сессией.
Отдельно запускать сервер в терминале не нужно. Это не Windows-служба и не
постоянный процесс: при закрытом Codex MCP не работает. Соединение с VPS и
нагрузка на production появляются только при вызове конкретного инструмента.

## Ограничения deploy

Операция берёт remote lock, запрещает dirty tree и non-fast-forward, сверяет
SHA с настроенной веткой на `origin`, требует `releases.orphaned.measured_at`
за последние 30 минут, сохраняет custom-format `pg_dump`, пересобирает оба
Compose-файла и ждёт публичный health endpoint. Автоматического rollback нет:
после несовместимой миграции он опаснее явной диагностики и ручного решения.
