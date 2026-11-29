# Практика 3, раздел 2.1: GitLab CE и Runner на web-server-2

Продолжение задания: [CI/CD, подготовка web-server-1, canary и blue/green](../docs/practice-3.md).

Основной playbook: **`playbooks/gitlab-vm.yml`**.
Поддерживаются **Debian 12 (bookworm), Debian 13 (trixie) и Ubuntu 22.04 (jammy)**,
архитектура amd64. ОС и codename определяются по Ansible facts; проверку ОС
нельзя убирать, чтобы не смешать Debian и Ubuntu repositories.
Используются только встроенные модули Ansible; отдельные collections не нужны.

## Что делает playbook

1. Выбирает репозитории по ОС. Для Debian восстанавливает подписанные base,
   updates и security в `debian.sources`, убирает ошибочные строки Ubuntu из
   legacy `.list` файлов с резервной копией. Основное зеркало — Yandex Debian,
   security — официальный Debian security. Для Ubuntu использует Yandex Ubuntu.
2. Устанавливает зависимости, включает SSH.
3. Добавляет подписанные репозитории Docker, GitLab CE и GitLab Runner.
4. Устанавливает Docker Engine, Buildx и Compose plugin, включает Docker.
5. Останавливает standalone Nginx из практики 1, освобождая порт 80 для
   встроенного Nginx GitLab. Пакет не удаляется. Это поведение можно отключить
   переменной `gitlab_stop_standalone_nginx: false`, если порт уже свободен.
6. Устанавливает GitLab CE и настраивает его registry: внешний порт 5000,
   внутренний 127.0.0.1:5001, чтобы избежать конфликта двух listeners.
7. Применяет конфигурацию и ждёт GitLab readiness с loopback.
8. Устанавливает Runner и при наличии credentials регистрирует Docker executor
   с privileged DinD, образом `docker:27-cli`, volumes `/certs/client` и `/cache`.

Секреты не записываются в репозиторий. Все задачи, обрабатывающие токены,
используют `no_log`. Повторный запуск не регистрирует тот же named runner
заново. Если API создал runner, но CLI-регистрация прервалась, токен временно
сохраняется на VM в root-only файле и повторно используется при следующем запуске.

## Подготовка inventory

На control node из практики 1 клонируйте или обновите этот репозиторий.
Ansible нужен на control node, а не на Windows-хосте VM.

```bash
cp playbooks/inventory.example.ini playbooks/inventory.ini
nano playbooks/inventory.ini
```

Замените `REPLACE_WITH_WEB_SERVER_2_IP` на **реальный** адрес web-server-2.
Пароли в inventory не указывайте. Пользователь `admin` должен иметь право
выполнять команды через sudo. Для SSH-ключа уберите `--ask-pass` из примеров.

## Восстановление после ошибки Ubuntu Jammy на Debian

Ошибка Missing key `871920D1991BC93C` в этой ситуации вызвана источниками
Ubuntu в Debian. Импорт ключей Ubuntu и отключение проверки подписей её не
исправляют: нужны пакеты и репозитории своей ОС.

Обновите репозиторий и повторите запуск `playbooks/gitlab-vm.yml` с начала.
В Semaphore используйте обычный новый запуск, без Start at task: исправление
APT выполняется до первой установки пакетов. Строки Ubuntu, включая ошибочные
Docker/GitLab Ubuntu repositories, удаляются из `/etc/apt/sources.list` и
`/etc/apt/sources.list.d/*.list`; изменённые файлы получают backup.
Дальнейшие vendor repositories выбираются для `debian` и фактического codename.

Если в inventory или Variable Group вручную задан Ubuntu `apt_mirror`, удалите
это значение. Debian использует `/usr/share/keyrings/debian-archive-keyring.gpg`;
если штатного keyring нет, playbook останавливается с пояснением.

## Первый запуск на чистой VM

У нового GitLab ещё нет проекта, API token или runner authentication token.
Поэтому сначала устанавливаются GitLab и Runner без регистрации:

```bash
ansible-playbook -i playbooks/inventory.ini playbooks/gitlab-vm.yml \
  --ask-pass --ask-become-pass
```

Откройте `http://<IP_WEB_SERVER_2>`. Для первого входа используйте `root` и
начальный пароль из `/etc/gitlab/initial_root_password` **на web-server-2**.
Этот файл сгенерирован GitLab и удаляется при последующих reconfigure после
истечения срока хранения; сохраните доступ к аккаунту при первом входе.

GitLab и privileged DinD в этой работе размещаются на выделенной учебной VM.
Заранее выделите ей достаточно RAM, CPU и диска для GitLab и сборок.
Порты SSH, GitLab HTTP и registry: 22, 80 и 5000; firewall плейбук не отключает.
HTTP соответствует заданию и предназначен для изолированного учебного стенда.

## Регистрация Runner: рекомендуемый способ

1. Создайте в GitLab проект `devops/devops-stack`.
2. Откройте **Settings → CI/CD → Runners → New project runner**.
3. Укажите tag **`dind`** и включите **Run untagged jobs**: verify-джобы из PDF
   не имеют tags и должны также попадать на этот runner.
4. Сохраните показанный authentication token с префиксом `glrt-` в Vault.

```bash
cp playbooks/vault.example.yml playbooks/vault.yml
nano playbooks/vault.yml
# Заполните vault_gitlab_runner_auth_token, остальные значения оставьте пустыми.
ansible-vault encrypt playbooks/vault.yml

ansible-playbook -i playbooks/inventory.ini playbooks/gitlab-vm.yml \
  --extra-vars @playbooks/vault.yml --ask-vault-pass \
  --ask-pass --ask-become-pass
```

Наличие токена автоматически включает регистрацию. Можно явно отключить её
через `-e gitlab_register_runner=false`.

## Альтернатива: создание runner через API, как задумано в PDF

В уже работающем GitLab создайте API access token со scope `create_runner`.
Нужны права администратора либо Owner для соответствующего namespace/project.
В `vault.yml` оставьте `vault_gitlab_runner_auth_token` пустым и задайте:

```yaml
vault_gl_api_token: "<API_TOKEN>"
vault_gl_project_id: 123 # ID вашего существующего проекта
```

Шифруйте файл и запускайте ту же команду с `--extra-vars @playbooks/vault.yml`.
Playbook вызывает **POST `/api/v4/user/runners`**, задаёт tag `dind` и получает
authentication token для локальной регистрации. Вымышленный endpoint
`GET /projects/:id/runner/registration/token` из примера не используется.

`--vault-id` задаёт источник пароля Vault, а не загружает переменные из файла;
для самих переменных здесь используется `--extra-vars @...`.

## Проверки после будущего запуска

На web-server-2:

```bash
sudo gitlab-ctl status
sudo gitlab-runner list
sudo gitlab-runner verify
curl -f 'http://127.0.0.1/-/readiness?all=1'
curl -i http://127.0.0.1:5000/v2/
```

`401 Unauthorized` у `/v2/` без credentials — ожидаемый ответ защищённого
registry. `/api/v4/version` требует аутентификации и не подходит для анонимного
readiness-теста. Убедитесь в UI, что runner online и имеет tag `dind`.

HTTP registry требует отдельной настройки клиентов Docker. В последующем
`.gitlab-ci.yml` dind-сервису понадобится аргумент
`--insecure-registry=<IP_WEB_SERVER_2>:5000`, либо настройте HTTPS.
TLS соединения job ↔ DinD на 2376 и TLS GitLab Registry — разные настройки.
Playbook не меняет существующий `/etc/docker/daemon.json` и не создаёт CI pipeline.

После смены URL, имени или токена уже зарегистрированного runner управляйте
его перерегистрацией явно: playbook сохраняет существующую локальную регистрацию.

## Локальная проверка без подключения к VM

```bash
ansible-playbook -i playbooks/inventory.example.ini playbooks/gitlab-vm.yml --syntax-check
ansible-playbook -i playbooks/inventory.example.ini playbooks/gitlab-vm.yml --list-hosts
```

Эти команды не устанавливают GitLab. Динамически подключаемые задачи Runner
также проверяются отдельно при подготовке репозитория. Реальное выполнение
на VM не выполнялось: нужны её адрес, sudo-доступ и выбранные credentials.

Перед публикацией выполнены `--syntax-check` основного playbook и отдельного
статического import задач Runner, `--list-hosts` и yamllint. Проверка прошла
на Ansible Core 2.20.11 в изолированном контейнере без подключения к VM.

Исправление Debian дополнительно проверено на Debian 13 (trixie): сначала
созданы ошибочные Jammy sources и Ubuntu vendor repositories, затем выполнены
реальные задачи восстановления APT из playbook. Восстановление native Debian
sources, установка prerequisites и обновление метаданных Debian/Docker/GitLab
CE/Runner прошли с включённой проверкой подписей (`failed=0`). GitLab и Docker
Engine в этом тесте не устанавливались; на пользовательскую VM тест не подключался.

## Исправления исходного примера

- `cache_valid_time` вместо несуществующего `update_cache_valid_time`.
- Отдельные APT pockets, включая security; `signed-by` вместо устаревшего `apt_key`.
- Автоматический выбор Debian/Ubuntu sources и безопасная остановка на неподдерживаемой ОС.
- Ruby-вызовы `external_url "..."` и `registry_external_url "..."` без `=`.
- `registry_enabled`, раздельные порты public/internal.
- Reconfigure только при изменениях и корректная проверка readiness.
- Текущий workflow `glrt-`, теги задаются в UI/API, а не несовместимыми CLI-флагами.
- Volumes передаются раздельно; регистрация не дублируется при каждом запуске.
- Подготовка нового GitLab и регистрация runner разделены, потому что project
  и его credentials появляются только после первой установки.

Источники: раздел 2.1 предоставленного задания и официальная документация:
[runner registration](https://docs.gitlab.com/runner/register/),
[runner creation API](https://docs.gitlab.com/api/users/#create-a-runner-linked-to-a-user),
[registry](https://docs.gitlab.com/administration/packages/container_registry/),
[GitLab platforms](https://docs.gitlab.com/install/package/),
[Docker Debian](https://docs.docker.com/engine/install/debian/).
