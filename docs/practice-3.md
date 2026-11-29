# Практика 3: GitLab CI/CD для приложения заметок

Подготовлены файлы оставшейся части задания `prz3.pdf`: загрузка проекта,
проверка Runner, CI/CD, сценарии A–C и все пять дополнений. По просьбе владельца
сейчас выполняется только работа с файлами. Команды ниже предназначены для
следующего этапа: они ещё не запускались на VM, пайплайны ещё не проверены в GitLab.

GitLab: **http://192.168.0.202/devops-stack/devops-stack**.
Registry после настройки раздела 2.1: `192.168.0.202:5000`.
IP `web-server-1` нужно подтвердить на самой VM командой `hostname -I`:
запись `192.168.0.170` найдена лишь в старом ARP-кэше Windows.
Доступ к локальной сети сейчас также может перекрывать маршрут AmneziaVPN.

## Что происходит при запуске

1. **verify:** Go-линтер, ESLint, Go unit-тесты, тесты скриптов деплоя и сбор
   списков зависимостей становятся доступны сразу благодаря `needs: []`.
2. **build:** после успешных проверок три независимые job собирают backend,
   frontend и TLS nginx через Docker-in-Docker и публикуют образы в GitLab Registry.
3. **deploy:** только для `main` и релизных тегов появляется ручная кнопка.
   Runner передаёт запрос по SSH; сервер скачивает образы и запускает Compose.
   Следующая job автоматически проверяет `/health`, страницу и API заметок.

Шаблоны `extends` задают общие образы, кэши, DinD и SSH. `rules` исключают
деплой из обычных веток и merge requests. `needs` задаёт зависимости между job,
а `resource_group` сериализует операции изменения VM из разных пайплайнов.
Проверки используют готовые контейнеры инструментов, поэтому глобальные пакеты
на Runner-хосте для Go и Node устанавливать не нужно.

Образы получают `$CI_COMMIT_SHORT_SHA`, например `a1b2c3d4`; релизный тег
`v1.0.0` становится Docker-тегом `v1.0.0`. Backend возвращает свою версию в
`X-App-Version`, frontend показывает её внизу страницы. Smoke проверяет версию,
чтобы успешный ответ от старого контейнера не был принят за успешный деплой.

## Файлы

| Файл | Назначение |
| --- | --- |
| `.gitlab-ci.yml` | Три стадии, параллельные проверки/сборки, выбор сценария |
| `.golangci.yml`, `frontend/eslint.config.js` | Настройки линтеров |
| `ci/test-go.sh` | Go-тесты, сохранение exit code, формирование JUnit |
| `ci/build.sh` | Login, сборка и push трёх образов |
| `ci/ship.py` | SSH/SCP без вывода секретов, передача запроса серверу |
| `ci/smoke.py` | Health, версия, страница, создание/чтение/список заметок |
| `ci/release_env.py` | Передача фактически проверенного тега следующей job |
| `deploy/docker-compose.*.yml` | Готовые образы для stable, canary и blue/green |
| `deploy/stackctl.py` | Серверный запуск, проверка здоровья и переключение входа |
| `deploy/tests/` | Тесты отката, валидации и защиты активного цвета |
| `playbooks/deploy-vm.yml` | Подготовка Debian/Ubuntu VM приложения |
| `playbooks/runner-concurrency.yml` | Три одновременные job зарегистрированного Runner |
| `scripts/sync-gitlab.ps1` | Перенос отслеживаемых файлов поверх истории GitLab |

## 1. Подготовить переменные и SSH

После восстановления доступа к VM в PowerShell создайте **отдельный ключ CI**:

```powershell
ssh-keygen -t ed25519 -f "$env:USERPROFILE/.ssh/devops-stack-ci" -C "gitlab-ci deploy"
```

Для неинтерактивной job оставьте passphrase пустой. Приватный ключ остаётся
в `.ssh` и GitLab Variables; публичный `.pub` понадобится Ansible. Это ключ
входа `admin` на VM приложения, отдельный от вашего ключа доступа к GitLab.

Узнайте отпечаток SSH-хоста через консоль **web-server-1**:

```bash
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

На Windows соберите строку known_hosts, сравните отпечаток с консолью VM:

```powershell
ssh-keyscan -t ed25519 <IP_WEB_SERVER_1> | Set-Content -Encoding ascii "$env:USERPROFILE/.ssh/devops-stack-known-hosts"
ssh-keygen -lf "$env:USERPROFILE/.ssh/devops-stack-known-hosts"
```

В GitLab **Settings → CI/CD → Variables** добавьте:

| Variable | Type / настройки | Значение |
| --- | --- | --- |
| `DEPLOY_HOST` | Variable | Подтверждённый IPv4 web-server-1 |
| `DEPLOY_USER` | Variable | `admin`, уже задано в YAML |
| `DEPLOY_SSH_PORT` | Variable | `22`, уже задано в YAML |
| `DB_PASSWORD` | Variable, Masked, Protected; expansion выключен | Одна постоянная строка, рекомендуется `openssl rand -hex 24` |
| `SSH_PRIVATE_KEY` | **File**, Visible, Protected; expansion выключен | Весь приватный ключ CI, включая завершающий перевод строки |
| `SSH_KNOWN_HOSTS` | **File**, Protected; expansion выключен | Проверенная строка из файла known_hosts |

Многострочный SSH-ключ нельзя нормально сохранить как Masked: поэтому для File
используется Visible. Скрипт ключ не печатает; доступ к Variables ограничьте.
Хост проверяется по заранее сохранённому ключу, `StrictHostKeyChecking` включён.

`CI_REGISTRY`, `CI_REGISTRY_IMAGE`, `CI_REGISTRY_USER`, `CI_REGISTRY_PASSWORD`
выдаёт GitLab автоматически. Включите Container Registry проекта; ожидаемый
`CI_REGISTRY_IMAGE`: `192.168.0.202:5000/devops-stack/devops-stack`.
Токен job используется только для pull/login и удаляется с временным Docker config.

Защитите `main` и релизные теги `v*` в настройках проекта, иначе Protected
variables будут недоступны. Задайте переменным scope `*`, чтобы они работали
для canary и blue/green. Не включайте `CI_DEBUG_TRACE` для job с секретами.

## 2. Подготовить VM приложения и Runner

Выполнять на control node, где установлен Ansible, после восстановления сети.
Скопируйте inventory и укажите реальный IP:

```bash
cp playbooks/deploy-inventory.example.ini playbooks/deploy-inventory.ini
nano playbooks/deploy-inventory.ini
```

Скопируйте шаблон переменных и вставьте целиком одну строку из
`devops-stack-ci.pub` в `deploy_public_key` (внутри кавычек):

```bash
cp playbooks/deploy-vars.example.yml playbooks/deploy-vars.yml
nano playbooks/deploy-vars.yml
```

Затем выполните:

```bash
ansible-playbook -i playbooks/deploy-inventory.ini playbooks/deploy-vm.yml \
  --ask-pass --ask-become-pass \
  -e @playbooks/deploy-vars.yml

ansible-playbook -i playbooks/deploy-inventory.ini playbooks/runner-concurrency.yml \
  --ask-pass --ask-become-pass
```

Если вход на control node уже настроен по ключу, `--ask-pass` не нужен.
Для Semaphore укажите эти playbook по очереди и используйте его SSH/Sudo
credentials. `deploy_public_key` можно передать в Environment как строку.

`deploy-vm.yml` выбирает Docker repository по фактической ОС: Debian 12/13
или Ubuntu 22.04, без смешивания источников. Он устанавливает Docker/Compose,
сохраняет существующие параметры `daemon.json`, добавляет только учебный HTTP
registry, устанавливает фиксированные root-owned Compose-файлы и контроллер.
Изменение Docker daemon при необходимости перезапускает Docker на этой VM.
После изменений `deploy/stackctl.py`, Compose-файлов или proxy-конфигураций
повторно выполните этот playbook до CI-деплоя: job передаёт только запрос
релиза, а серверные файлы обновляет Ansible.

CI входит как `admin` и запускает через `sudo -n` только
`/usr/local/sbin/devops-stack-ctl`. Compose-файлы устанавливает Ansible; job не
может подменить их архивом. Контроллер ограничен указанным registry-проектом.
Право деплоя всё равно доверенное: образ приложения получает пароль БД.

В `/opt/devops-stack` контроллер хранит `.stable.env`, `.canary.env`,
`.blue.env`, `.green.env` с правами **root:root 0600** и метаданные релизов.
Каталог имеет 0700. Изменение `DB_PASSWORD` после первой инициализации
отклоняется: переменная Postgres сама по себе не меняет пароль существующей БД.
Volumes при неудачном деплое и откате не удаляются, image prune не вызывается.

На web-server-2 проверьте зарегистрированный Runner:

```bash
sudo gitlab-runner list
sudo gitlab-runner verify
sudo grep -E '^concurrent|privileged|volumes|limit' /etc/gitlab-runner/config.toml
```

В GitLab Runner должен быть online, иметь тег `dind`, разрешать **Run untagged
jobs**, privileged Docker executor и volumes `/certs/client`, `/cache`.
Общий `concurrent = 3`; индивидуальный `limit` должен быть 0 либо не меньше 3.
`needs: []` разрешает параллельный старт, а эти лимиты дают ему реальные слоты.
Один CPU делит время между контейнерами; одновременность не гарантирует ускорение.

Для контрольного эксперимента 5.1 используйте отдельную ветку:
временно замените у `test:unit` `needs: []` на `needs: ["lint:go"]`, сравните
граф и время с независимым запуском при одинаковых лимитах Runner. Эта ветка
нужна только для замера; в main остаётся независимый запуск. Запишите реальные
длительности, включая влияние кэшей и ограничений CPU.

DinD общается с Docker CLI через TLS на 2376. `--insecure-registry` относится
только к HTTP registry учебного GitLab; TLS между CLI и DinD остаётся включённым.

## 3. Перенести файлы в существующий GitLab-проект

GitHub и GitLab сейчас имеют разные истории. Сохраните текущую историю GitLab:
скрипт клонирует её в новую папку, копирует **только отслеживаемые Git файлы**
из подготовленного репозитория и создаёт обычный коммит. Он не копирует `.env`,
приватные ключи, node_modules и другие неотслеживаемые файлы, не делает force push.
Сначала убедитесь, что исходный репозиторий обновлён и изменения закоммичены.

```powershell
cd C:\Users\maus1\GolandProjects\ansible-playbooks
git pull --ff-only
.\scripts\sync-gitlab.ps1 -Destination C:\Users\maus1\GolandProjects\devops-stack-ci
# Просмотрите коммит и отправьте, когда будете готовы запускать CI:
git -C C:\Users\maus1\GolandProjects\devops-stack-ci show --stat
git -C C:\Users\maus1\GolandProjects\devops-stack-ci push origin main
```

Папка Destination должна быть новой. При необходимости заранее настройте
`git config user.name` и `git config user.email`. Для push нужен ваш ключ
пользователя GitLab. Если `git@...` просит пароль, обычно не сработал вход по
ключу: у служебного пользователя `git` не вводится пароль вашей учётной записи.

После push GitLab автоматически находит `.gitlab-ci.yml`. В Settings → CI/CD
выключите Auto DevOps, чтобы в упражнении использовать только этот pipeline.

## 4. Сценарий A: успешный основной релиз

Перед первым запуском посмотрите на web-server-1 `sudo docker compose ls`
и `sudo ss -lntp`. Порты из таблицы ниже должны быть свободны для этого контура.
Если там уже работает стек практики 2, согласуйте его Compose project и
существующий пароль/volume БД; не удаляйте volume ради освобождения порта.

1. Откройте **Build → Pipelines** для коммита `main`.
2. Дождитесь пяти зелёных verify job и трёх build job.
3. Нажмите ▶ у `deploy`. По умолчанию `DEPLOY_STRATEGY=stable`.
4. Дождитесь автоматической `smoke` и откройте `https://<IP_WEB_SERVER_1>:8443`.

Сборки проверяют exit code линтеров/тестов, поэтому ошибка блокирует build и
деплой. `go install` ставит отдельный JUnit-конвертер, не меняя go.mod приложения.
`test:unit` сохраняет текстовый лог и JUnit даже при провале теста. GitLab
показывает результаты в Tests. `deps:list` сохраняет `go.mod.all` и `npm.ls`.
Это фактически разрешённые версии; воспроизводимость также опирается на
go.mod/go.sum, package-lock.json и версии инструментов.

Проверка `/health` требует 200, `db=true` и ожидаемый `X-App-Version`.
Тест API создаёт заметку, читает её по ID и находит в списке. Заметка остаётся
в учебной БД: API практики 2 не имеет update/delete, поэтому полный CRUD
здесь не заявляется. Самоподписанный сертификат допустим для этого стенда;
проверка доверия TLS отключена только в smoke и внутренних проверках стенда.

## 5. Сценарий B: fail-fast и отсутствие деплоя из MR

В отдельной ветке GitLab checkout:

```bash
git switch -c demo/fail-test
# Временно измените ожидаемый статус в одном api_test.go на неправильный.
git add backend/api_test.go
git commit -m "Demonstrate failing unit test"
git push -u origin demo/fail-test
```

Создайте MR в `main`, но не сливайте ошибку. Ожидается красная `test:unit`,
JUnit с провалом, отсутствие build и deploy. Верните правильный тест новым
коммитом в этой ветке: проверки и build станут зелёными, deploy в MR всё равно
отсутствует. Аналогично продемонстрируйте unused import для Go-линтера.
Сохраните ссылки на оба пайплайна и граф одновременно работающих fast jobs.

## 6. Сценарий C: откат stable без нового коммита

Сначала выпустите версию N, запишите её короткий SHA, затем выпустите N+1.
В **новом запуске того же main pipeline** задайте Variable
`IMAGE_TAG=<SHA_версии_N>`, нажмите ручной `deploy`. Сборки всё ещё маркируют
текущий commit; deploy выбирает сохранённые образы N. Это позволяет откатить
код без изменения Git-истории. Можно также передать IMAGE_TAG при ручном
запуске deploy: фактический тег передаётся smoke через dotenv artifact.

Старые образы должны оставаться в Registry; его cleanup policy не должна
удалять версии, которые понадобятся для отката. Контроллер откатывает старый
env при неудачном старте, но изменения схемы/данных БД автоматически не отменяет.
В учебном приложении используется совместимое создание таблицы.

Для точного сценария с красным smoke из PDF на учебном стенде можно в версии
N+1 заменить **только** запрос `List` в `backend/database.go`:
`FROM notes ORDER BY id` → `FROM notes_missing ORDER BY id`.
Go unit-тесты используют fakeStore, поэтому эту SQL-ошибку обнаружит именно
smoke: `/health` проверяет соединение, а чтение списка вернёт 503. После
демонстрации отката восстановите SQL обычным исправляющим коммитом.
Эта поломка сейчас в рабочий код не внесена.

## Сценарий D: проверить хранение секретов

Реальные DB_PASSWORD, приватный SSH-ключ и registry token должны существовать
только в защищённых Variables, временном запросе по SSH и root-only env на VM.
В консоли VM можно проверить права без вывода значений:

```bash
sudo stat -c '%U:%G %a %n' /opt/devops-stack/.stable.env
# Ожидается root:root 600
```

Проверьте `git status` перед коммитом и просмотрите историю на наличие
**фактических значений** секретов. Команда из PDF `git log -p | grep -i password`
в этом проекте закономерно находит имена переменных, настройки и примеры;
это не доказательство утечки. Приватные ключи и заполненные env/Vault-файлы
в Git не добавляются. Не вставляйте вывод секретов в отчёт.

## 7. Релиз по тегу — дополнение 5.3

В GitLab checkout после успешного `main`:

```bash
git switch main
git pull --ff-only
git tag v1.0.0
git push origin v1.0.0
```

Строго `vX.Y.Z`: workflow создаёт tag pipeline, образы получают этот тег,
затем появляется ручной deploy и автоматический smoke. Для получения
Protected variables шаблон тегов `v*` должен быть защищён заранее.

## 8. Canary — дополнение 5.4

Сначала нужен успешно работающий stable. Создайте pipeline для новой версии
main через **New pipeline** с Variable `DEPLOY_STRATEGY=canary`.

1. После сборки нажмите `canary`: кандидат backend запускается рядом со stable.
2. `canary:check` автоматически выполняет 100 health-запросов, до 10 одновременно;
   требуется минимум 99 успешных. Дополнительно проверяет страницу и API заметок.
3. После успеха нажмите `canary:promote`. Это обновит stable тем же тегом.
4. `canary:promoted-smoke` проверит основной вход; временный canary будет остановлен.

Canary доступен через **HTTPS :8444**, имеет отдельный TLS nginx и backend,
использует БД и frontend stable. Основной HTTPS :8443 до promotion продолжает
отдавать старую версию. В controller есть проверка тега кандидата: чужой более
новый canary нельзя случайно продвинуть из старого пайплайна. Это отдельный
тестовый вход, процент пользовательского трафика автоматически не распределяется.
Скриншот/лог с 99–100/100 фиксируется после реального запуска.

## 9. Blue/green — дополнение 5.5

Это отдельный демонстрационный контур на той же VM:

| Вход | Порт HTTPS | Состав |
| --- | --- | --- |
| Stable | 8443 | Основной обычный стек |
| Canary | 8444 | Кандидат API и proxy, общая БД stable |
| Blue | 9443 | Свои db/backend/frontend/nginx, свой volume |
| Green | 9445 | Свои db/backend/frontend/nginx, свой volume |
| Blue/green gateway | **9440** | Общий вход, маршрутизирующий на активный цвет |

Для первой версии создайте pipeline с `DEPLOY_STRATEGY=bluegreen`,
`DEPLOY_COLOR=blue`. Нажмите `bluegreen:stage`, дождитесь `bluegreen:check`,
затем нажмите `bluegreen:switch`. Откройте `https://<IP_WEB_SERVER_1>:9440`.

Для следующей версии повторите с `DEPLOY_COLOR=green`. Проверка идёт через
9445, пока общий вход ещё обслуживает blue. `bluegreen:switch` проверяет
конфигурацию nginx и перезагружает её; затем `bluegreen:public-smoke` проверяет
9440 и версию. Blue остаётся запущенным для быстрого возврата.

Чтобы вернуть предыдущий цвет, создайте pipeline main с
`DEPLOY_STRATEGY=bluegreen-rollback`, нажмите `bluegreen:rollback`. Новые образы
не собираются; контроллер проверяет здоровье предыдущей версии и меняет маршрут.
Старые контейнеры и volumes сохраняются. Активный цвет нельзя перезаписать
через stage: следующий релиз направляйте в неактивный цвет.

У цветов **независимые БД**, как требует упражнение: заметки blue и green
могут различаться, откат возвращает также прежний набор данных. Миграция и
репликация данных в это учебное переключение не входят. Отдельный порт 9440
позволяет выполнять упражнение рядом со stable без конфликта слушателей.

## Что приложить к отчёту после запуска

- Граф параллельных fast jobs, зелёный pipeline main, ручной deploy и успешный smoke.
- Красный тест/линтер в MR, JUnit с ошибкой, отсутствие deploy в MR.
- Артефакты go.mod.all и npm.ls, список трёх образов с SHA и тегом v1.0.0.
- Версия N → N+1 → N без нового коммита; заметки сохраняются в stable volume.
- Canary 99–100/100 и promotion; blue → green → blue через общий вход 9440.
- Наличие File/Protected variables без раскрытия значений и root-only env на VM.

Автоматически сфабрикованных скриншотов/результатов нет. Локальные проверки
описаны в [practice-3-validation.md](practice-3-validation.md); сетевые сценарии
нужно выполнить и зафиксировать после восстановления доступа к VM.

## Исправления примеров PDF и источники

Учтены фактический namespace проекта, путь `/health`, сборка третьего образа
nginx, сохранение exit code Go-тестов, JUnit из текстового `go test -v`,
однократный `cd`, HTTPS-прокси для canary, независимые Compose projects и
передача тега при rollback. Секреты не добавляются в Git и не попадают в артефакты.
TLS-ключ nginx создаётся при сборке и включается в учебный образ согласно
практике 2: доступ к образу означает доступ к этому учебному ключу.

- [GitLab: SSH keys in CI](https://docs.gitlab.com/ci/jobs/ssh_keys/)
- [GitLab: Docker-in-Docker](https://docs.gitlab.com/ci/docker/using_docker_build/)
- [GitLab CI YAML: needs, rules, artifacts](https://docs.gitlab.com/ci/yaml/)
- [GitLab Runner: concurrent и limit](https://docs.gitlab.com/runner/configuration/advanced-configuration/)
- [golangci-lint: установка](https://golangci-lint.run/docs/welcome/install/local/)
- [go-junit-report](https://github.com/jstemmer/go-junit-report)
