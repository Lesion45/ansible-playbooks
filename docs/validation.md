# Проверки перед публикацией

Дата: 29 ноября 2026 года.

## Go API

- `go mod verify` — все модули проверены.
- `go test ./... -v -cover` — все тесты прошли; покрытие основного пакета 44,8%.
- `go vet ./...` — замечаний нет.
- Linux-бинарники API и healthcheck собраны в multi-stage образе.

## Фронтенд

- Зафиксированы `package-lock.json` и Vite 7.3.8.
- `npm run build` — успешно локально и в Linux Docker builder.
- `npm audit --audit-level=low` — 0 известных уязвимостей на момент проверки.

## Docker и конфигурация

- `docker compose --env-file .env.example config --quiet` — успешно.
- Отдельно проверено объединение основного Compose с каждым файлом
  `diagnostics/wrong-host.yml`, `startup-race.yml`, `low-memory.yml`.
- Три штатных Docker-образа успешно собраны.
- `nginx -t` для frontend и TLS gateway выполнен во время сборки — успешно.
- Повторная сборка использует кэш зависимостей.
- Штатные пользователи образов: backend — `app`, frontend/gateway — `nginx`.
- Backend имеет exec-form CMD: `["/app/notes"]`.

Размеры по `docker image inspect` (Linux amd64, до сжатия при передаче):

| Образ | Размер, байт |
| --- | ---: |
| `devops-notes-api:local` | 10 686 648 |
| `devops-notes-web:local` | 25 973 077 |
| `devops-notes-gateway:local` | 25 973 833 |

## Скрипты

Проверен синтаксис PowerShell, shell-скриптов и Python smoke-скрипта.

## Границы проверки

По указанию владельца развёртывание не выполнялось. `docker compose up`
не запускался. Сборка образов выполняет только build-стадии, без поднятия
сервисов приложения. Временный самоподписанный сертификат для проверки
сборки хранится вне Git и не переносится в репозиторий.

Не проводились runtime-проверки PostgreSQL/CRUD через TLS, сохранения volume,
реального SIGTERM, гонки запуска, OOM и второго экземпляра на VM. Для них
подготовлены инструкции в README; ожидаемые признаки не выдаются за
фактические результаты.
