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
  `canary_status`, `catalog_counts`, `unavailable_releases`.
- `mangalibre_deploy_preflight` — clean tree, точный SHA `origin/master`,
  fast-forward, свежая канарейка, Compose и диск.
- `mangalibre_deploy` — backup PostgreSQL и выкладка точного SHA через
  `git merge --ff-only` и production Compose.

Произвольных SQL и shell-команд намеренно нет. Restore, rollback, удаление
данных и изменение canary baseline не входят в MCP.

## Доступ и секреты

Создайте локальный SSH alias `mangalibre-prod` в `~/.ssh/config`. Приватный ключ
остаётся в системном `ssh-agent`/хранилище ОС. Не помещайте ключ, пароль БД или
GitHub App private key в репозиторий и переменные MCP.

```sshconfig
Host mangalibre-prod
    HostName SERVER_ADDRESS
    User deploy
    IdentityFile ~/.ssh/mangalibre_prod
    IdentitiesOnly yes
```

Сначала проверьте вручную: `ssh mangalibre-prod true`. Fingerprint хоста должен
быть заранее проверен: MCP использует `StrictHostKeyChecking=yes`.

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
MANGALIBRE_OPS_REMOTE_DIR = "/opt/mangalibre"
MANGALIBRE_OPS_HEALTH_URL = "https://mangalibre.ru/api/health"
MANGALIBRE_OPS_BACKUP_DIR = "/opt/backups/mangalibre"
MANGALIBRE_OPS_DEPLOY_BRANCH = "master"
MANGALIBRE_OPS_ALLOW_DEPLOY = "false"
```

Начинайте с `MANGALIBRE_OPS_ALLOW_DEPLOY=false`. После проверки read-only
инструментов и SSH-доступа включите deploy вручную и перезапустите MCP. Для
выкладки требуется дважды передать один и тот же полный 40-символьный SHA.

## Ограничения deploy

Операция берёт remote lock, запрещает dirty tree и non-fast-forward, сверяет
SHA с настроенной веткой на `origin`, требует `releases.orphaned.measured_at`
за последние 30 минут, сохраняет custom-format `pg_dump`, пересобирает оба
Compose-файла и ждёт публичный health endpoint. Автоматического rollback нет:
после несовместимой миграции он опаснее явной диагностики и ручного решения.
