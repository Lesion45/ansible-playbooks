# Локальная проверка файлов практики 3

Дата: 29 ноября 2026. Работа выполнена без управления экраном и без подключения
к VM. Контейнеры инструментов использовались только для тестов, компиляции,
линтинга и проверки конфигураций; приложение/БД на VM не разворачивались.

| Проверка | Фактический результат |
| --- | --- |
| `go test ./... -v -count=1` через `ci/test-go.sh`, Go 1.27 Alpine | PASS: 9 верхнеуровневых тестов, 11 записей JUnit с учётом subtests |
| Преднамеренно падающий тест во временной копии | Exit code 1 сохранён; JUnit содержит 1 failure |
| golangci-lint v2.15.0, конфигурация репозитория | 0 issues |
| ESLint 10.16.0 | PASS |
| `npm run build`, Vite 7.3.8 | PASS |
| `npm audit --omit=optional` | 0 vulnerabilities на момент проверки |
| Docker build backend с `APP_VERSION=ci-validation` | PASS |
| Docker build frontend с `APP_VERSION=ci-validation` | PASS, включая nginx -t в runtime-слое |
| `python -m unittest discover -s deploy/tests -v` | 16 тестов PASS |
| Ansible syntax-check deploy-vm.yml и runner-concurrency.yml, ansible-core 2.20 | PASS; host-pattern warnings ожидаемы без настоящего inventory |
| `.gitlab-ci.yml` по официальной JSON Schema GitLab | PASS |
| Проверка needs и ацикличности графа после extends/rules | PASS: main 10 job, branch/MR 8, release tag 10, canary/bluegreen 12, rollback 6 |
| `docker compose config --quiet` | PASS для stable, canary, blue, green, edge |
| `nginx -t` с временным сертификатом | PASS для canary и blue/green gateway |
| Синтаксис shell-скриптов CI и PowerShell sync | PASS |

Unit-тесты контроллера проверяют отказ от небезопасных архивов/ссылок,
постороннего registry и неверного тега, неизменность пароля существующей БД,
запрет обновления активного цвета, возврат предыдущего env после провала,
неизменность маршрута/active-state при неудачном переключении и выбор
предыдущего цвета для rollback. Docker и HTTPS в них заменены заглушками:
это проверка логики, а не доказательство работоспособности живого стека.
Тесты SSH-клиента дополнительно проверяют передачу ручного тега и реально
восстановленной версии, проверку ключа хоста, отказ от SSH option injection,
File-переменные и отсутствие пароля/токена в публичных артефактах.

Схема CI и локальная проверка графа не заменяют **CI Lint на установленной
версии GitLab**. Не выполнены: реальный DinD в Runner, push в его Registry,
SSH/SCP, Ansible apply на VM, smoke/100 запросов к canary, фактические
переключения blue/green, демонстрации графа, тегового релиза и отката.
Они отложены по решению владельца «работаем только с файлами».

Обычный Compose из практики 2 сохранён. Все новые варианты запуска находятся
в `deploy/`, тестовая SQL-поломка в код не внесена. Секреты и пользовательский
SSH public key не включены в подготовленный коммит.

Схема для проверки: [GitLab ci.json](https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/assets/javascripts/editor/schema/ci.json).
