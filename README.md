# Ansible playbooks и Docker-стек заметок

- **Практика 1:** `nginx.yml` — установка Nginx через Ansible/Semaphore.
- **Практика 2:** приложение заметок, multi-stage образы, Compose и TLS.
- **Практика 4:** [один запуск для Ansible, идемпотентности, v1/v2 и отката](pz4/README.md): `bash scripts/practice4.sh` на control node.
- **Практика 3, раздел 2.1:** [подготовка GitLab CE + Runner](playbooks/README.md), playbook `playbooks/gitlab-vm.yml`.
- **Остальная практика 3:** [CI/CD, canary, blue/green и откаты](docs/practice-3.md), `.gitlab-ci.yml` и `playbooks/deploy-vm.yml`.

Подготовлен GitLab CI: проверки и сборки запускаются автоматически,
развёртывание запускается вручную. Живой запуск на VM отложен; сначала
настройте переменные и SSH по инструкции практики 3.
Разбор требований и исправлений примеров: [docs/practice-2.md](docs/practice-2.md).
Фактические результаты проверки: [docs/validation.md](docs/validation.md).
Демонстрация для скриншотов практики 2: [инструкция и скрипт](docs/practice-2-screenshots.md).

## Структура

```text
nginx.yml                 # исходный Ansible playbook практики 1
docker-compose.yml        # PostgreSQL, Go, frontend, TLS gateway, optional Adminer
.env.example              # шаблон, настоящий .env игнорируется
backend/                  # Go API, unit-тесты, Dockerfile и Dockerfile.bad
frontend/                 # Vite SPA, lockfile и multi-stage Dockerfile
nginx/                    # TLS gateway, конфиг, генератор сертификата
scripts/                  # подготовка локальных секретов и smoke-проверка
diagnostics/              # намеренные поломки для самопроверки
docs/practice-2.md         # соответствие заданию и исправления PDF
.gitlab-ci.yml            # verify → build → ручной deploy → smoke
ci/                       # сборка, JUnit, SSH и проверки релиза
deploy/                   # stable, canary, blue/green и серверный controller
docs/practice-3.md         # настройка и объяснение CI/CD по шагам
```

## Требования

Docker Engine/Desktop с Linux containers, Docker Compose v2 и BuildKit.
Для подготовки учебного сертификата нужен OpenSSL. Для локальных проверок:
Go 1.22+, Node.js 22.13+ (ветка 22) или 24+ и npm. В Docker сборка использует Go 1.27 и Node 22.

## Локальные проверки без развёртывания

```bash
cd backend
go mod verify
go test ./... -v
go vet ./...
cd ../frontend
npm ci
npm run build
cd ..
docker compose --env-file .env.example config --quiet
```

Unit-тесты используют `httptest` и fake storage: PostgreSQL для них не нужен.
Проверяются готовность/отказ БД, создание и чтение заметки, валидация JSON,
размер запроса, коды ошибок и экранирование пароля в URL.

## Подготовка к будущему запуску

Эти команды создают только локальные `.env` и `nginx/ssl/`, не запускают стек.
Секреты и приватные ключи не добавляйте в Git.

Linux/control node:

```bash
sh scripts/prepare.sh
```

Windows PowerShell, с установленным OpenSSL либо Git for Windows:

```powershell
.\scripts\prepare.ps1
```

Существующие `.env` и сертификат сохраняются. `DB_PASSWORD` должен быть
случайным и отличаться от шаблона. Если уже создан PostgreSQL volume, изменение
переменной не меняет пароль роли в существующей БД: сначала смените его в БД
либо создайте отдельный проект с новым volume.

## Явный запуск, когда понадобится

Из корня репозитория после подготовки секретов:

```bash
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
```

Страница: `https://localhost:8443`. Сертификат самоподписанный, предназначен для
учебного стенда. Для VM используйте её IP вместо localhost; в сертификате
прописаны localhost/devops-stack.local, поэтому проверка по IP даст также
несовпадение имени. Для лабораторных curl-проверок ниже используется `-k`.
HTTP на `http://localhost:8080` перенаправляется на HTTPS.

Внешние порты доступны только у gateway; backend, frontend и PostgreSQL
общаются по внутренней Docker-сети. На хосте с Semaphore стек запускается
отдельным Compose-проектом и не использует его volume или порты 3000/5432.

```bash
curl -k https://localhost:8443/health
# {"status":"ok","db":true}
curl -k https://localhost:8443/api/notes
curl -k -X POST https://localhost:8443/api/notes \
  -H 'Content-Type: application/json' \
  -d '{"title":"first","body":"hello"}'
python3 scripts/smoke.py
```

Smoke-скрипт добавляет одну тестовую заметку и проверяет её чтение. В Windows
используйте `python` и `curl.exe` вместо возможного PowerShell alias `curl`.

Данные сохраняются в named volume. Обычный `docker compose down` volume
не удаляет. Чтобы проверить сохранность, создайте заметку, выполните `down`,
затем `up -d --wait` и снова запросите список.

## Самопроверка: порядок диагностики

Все следующие команды выполняются только на отдельном учебном стенде, когда
разрешён запуск контейнеров. Создавайте выводы по фактическому результату;
ниже указаны ожидаемые признаки, а не результаты уже проведённого деплоя.

```bash
docker compose ps -a
docker compose logs --tail=80 backend db nginx
docker inspect "$(docker compose ps -aq backend)"
docker compose top backend
docker stats --no-stream
# Только после осмотра логов и состояния:
docker compose exec backend id
```

### 1. Неверный адрес БД

```bash
docker compose -f docker-compose.yml -f diagnostics/wrong-host.yml up -d --no-deps backend
docker compose ps -a
docker compose logs --tail=80 backend
docker inspect "$(docker compose ps -aq backend)"
```

`localhost:5432` ищет БД внутри backend: ожидаются connection refused,
`/health` со статусом `503`, затем `unhealthy`. Восстановление:

```bash
docker compose up -d --wait
```

### 2. Гонка готовности

```bash
docker compose -f docker-compose.yml -f diagnostics/startup-race.yml up -d --force-recreate db backend
docker compose logs -f backend db
```

Override отключает healthcheck БД, меняет условие на `service_started` и
задерживает PostgreSQL на 15 секунд. Backend успевает стартовать до БД,
сообщает об отсутствии готовности и позднее восстанавливается. Исходный
Compose ждёт `service_healthy` и избегает этой гонки. Вернуть штатный режим:

```bash
docker compose up -d --force-recreate --wait
```

### 3. Память и OOM

```bash
docker compose -f docker-compose.yml -f diagnostics/low-memory.yml up -d --no-deps backend
docker inspect "$(docker compose ps -aq backend)" --format '{{.HostConfig.Memory}}'
```

Небольшое приложение может работать и с 64 MiB: один лимит не доказывает OOM.
Для воспроизводимой проверки запустите отдельный контейнер того же образа
с явным диагностическим CLI-режимом; он не запускается автоматически:

```bash
docker run --name notes-oom-demo --memory=64m --cpus=1 --restart=no \
  -e ENABLE_MEMORY_PROBE=1 devops-notes-api:local /app/notes memory-probe
docker ps -a --filter name=notes-oom-demo
docker logs notes-oom-demo
docker inspect notes-oom-demo --format '{{.State.ExitCode}} {{.State.OOMKilled}}'
docker events --since 10m --until 0s --filter container=notes-oom-demo
# Ожидается 137 true. Сам по себе exit 137 также бывает от обычного SIGKILL.
docker compose up -d --wait
```

Диагностический контейнер оставлен для осмотра. После проверки его можно
удалить вручную: `docker rm notes-oom-demo`.

### 4. Graceful shutdown и PID 1

```bash
docker compose top backend
docker compose stop backend
docker compose logs --tail=40 backend
docker inspect "$(docker compose ps -aq backend)" --format '{{.State.ExitCode}}'
docker compose start backend
```

В top должен быть `/app/notes`, в логах —
`SIGTERM received, shutting down gracefully...` и `server stopped`.
При штатной остановке ожидается exit 0.

### 5. TLS, кэш и размеры

```bash
openssl s_client -connect localhost:8443 -servername localhost -showcerts
docker compose build --progress plain backend
docker compose build --progress plain backend
docker image ls devops-notes-api
docker image history devops-notes-api:local
docker build -f backend/Dockerfile.bad -t devops-notes-api:bad backend
docker image ls devops-notes-api
docker system df
```

Во второй сборке ожидаются CACHED-слои. Изменение Go-исходников не должно
сбрасывать слой загрузки модулей. `Dockerfile.bad` намеренно сохраняет
компилятор, исходники, фиктивный DSN в ENV, работает от root, имеет shell-form
CMD и не содержит healthcheck. Штатный runtime содержит только приложение,
healthcheck и минимальную Alpine. Размеры и время записывайте по своему выводу.
Глобальный `docker system prune` автоматически не выполняется: он затрагивает
также другие проекты на хосте. Не используйте `--volumes` для учебной очистки.

## Дополнительно

```bash
docker compose --profile debug up -d adminer
# http://localhost:8081 — server: db; user/database: notes; password из .env
docker compose --profile debug stop adminer
```

Второй независимый экземпляр на другой VM: клонируйте репозиторий, подготовьте
новые `.env` и сертификат, затем явно выполните `docker compose up -d --build --wait`.
На одном хосте нужны другой `COMPOSE_PROJECT_NAME` и свободные HTTPS/HTTP/ADMINER
порты; Compose создаст отдельный volume для нового проекта.

Для разработки без контейнеризации фронтенда: запустите backend с доступной
PostgreSQL, затем `cd frontend && npm ci && npm run dev`. Vite проксирует API
на `localhost:8000`; этот HTTP dev-режим отличается от TLS runtime.

## Semaphore: практика 1

Repository: `https://github.com/Lesion45/ansible-playbooks.git`, branch `main`,
playbook `nginx.yml`, группа inventory — `web-servers`.
Для SSH задаётся пользователь `admin`. Для sudo создайте отдельные
Login with password credentials: login пустой, password — пароль `admin`.
Выберите эту запись в поле Sudo Credentials инвентаря. Секреты сохраняются
в Key Store, а не в репозитории.

## Источники

- Задание «Практическое занятие 2: Docker в production», предоставленное владельцем.
- [Docker: build secrets](https://docs.docker.com/build/building/secrets/)
- [Docker: Compose build specification](https://docs.docker.com/reference/compose-file/build/)
- [Vite: требования к Node.js](https://vite.dev/guide/)
