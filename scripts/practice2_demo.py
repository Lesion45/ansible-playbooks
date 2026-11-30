#!/usr/bin/env python3
"""Interactive practice 2 demonstration. All application changes use a dedicated project."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import http.client
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

PROJECT = 'practice2-screens'
MARKER = '# Managed by scripts/practice2_demo.py'


class Demo:
    def __init__(self, root, args):
        self.root, self.args = Path(root), args
        self.env_file = self.root / '.env.practice2-demo'
        reports = self.root / 'reports'
        reports.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.output = Path(tempfile.mkdtemp(prefix='practice2-' + datetime.now().strftime('%Y%m%d-%H%M%S-'),
                                          dir=reports))
        self.log = None
        self.environment = dict(os.environ, COMPOSE_ANSI='never', BUILDKIT_PROGRESS='plain')
        self.environment.pop('COMPOSE_PROFILES', None)
        self.https_port, self.http_port = 18443, 18080
        self.base = 'https://127.0.0.1:18443'
        self.note_id = None

    def say(self, value=''):
        print(value, flush=True)
        if self.log:
            self.log.write(str(value) + '\n')
            self.log.flush()

    def run(self, command, *, check=True, timeout=600, tail=None):
        self.say('$ ' + shlex.join(str(part) for part in command))
        result = subprocess.run(command, cwd=self.root, env=self.environment, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding='utf-8', errors='replace', timeout=timeout)
        # Keep complete build/diagnostic output on disk; shorten only the terminal view.
        output = result.stdout.rstrip()
        if self.log and output:
            self.log.write(output + '\n')
            self.log.flush()
        lines = output.splitlines()
        if tail and len(lines) > tail:
            print(f'... полный вывод сохранён в {self.log.name if self.log else self.output}', flush=True)
        print('\n'.join(lines[-tail:] if tail else lines), flush=True)
        if result.returncode:
            self.say(f'[exit code: {result.returncode}]')
        if check and result.returncode:
            raise RuntimeError(f'Команда завершилась с кодом {result.returncode}: {command[0]}')
        return result

    def compose(self, *arguments, override=None, **kwargs):
        command = ['docker', 'compose', '--project-directory', str(self.root), '-p', PROJECT,
                   '--env-file', str(self.env_file), '-f', str(self.root / 'docker-compose.yml')]
        if override:
            command += ['-f', str(self.root / 'diagnostics' / override)]
        return self.run(command + list(arguments), **kwargs)

    def setup_env(self):
        if not self.env_file.exists():
            # Exclusive create: never replace an existing password or the project's .env.
            fd = os.open(self.env_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write(f'{MARKER}\nDB_PASSWORD={secrets.token_hex(24)}\n'
                             'HTTPS_PORT=18443\nHTTP_PORT=18080\nADMINER_PORT=18081\n')
        lines = self.env_file.read_text().splitlines()
        if not lines or lines[0] != MARKER:
            raise ValueError('Неизвестный .env.practice2-demo: скрипт не будет менять этот файл.')
        values = dict(line.split('=', 1) for line in lines[1:] if line and not line.startswith('#'))
        if (set(values) != {'DB_PASSWORD', 'HTTPS_PORT', 'HTTP_PORT', 'ADMINER_PORT'}
                or values['HTTPS_PORT'] != '18443' or values['HTTP_PORT'] != '18080'
                or values['ADMINER_PORT'] != '18081'
                or len(values['DB_PASSWORD']) != 48
                or any(c not in '0123456789abcdef' for c in values['DB_PASSWORD'])):
            raise ValueError('Неверные параметры .env.practice2-demo; ожидается исходный формат скрипта.')
        self.env_file.chmod(0o600)
        # Explicit environment defeats inherited shell overrides of Compose interpolation.
        self.environment.update(values)

    def pause(self, caption='Сделай скриншот этого результата.'):
        self.say('\n' + caption)
        if not self.args.auto:
            input('Нажми Enter для продолжения (Ctrl+C — остановить демонстрацию)… ')

    def section(self, number, title, function):
        path = self.output / f'{number:02d}.txt'
        with path.open('w', encoding='utf-8') as stream:
            self.log = stream
            self.say('=' * 70)
            self.say(f'ПРАКТИКА 2 / СКРИНШОТ {number:02d}: {title}')
            self.say(f'Время: {datetime.now().astimezone().isoformat(timespec="seconds")}')
            self.say(f'Compose project: {PROJECT}; отчёт: {path.name}')
            self.say('=' * 70)
            try:
                function()
                self.say('\nPASS: ' + title)
                self.pause()
            finally:
                self.log = None

    def request(self, path, body=None, expected=200):
        payload = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=payload,
                                         headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=8, context=ssl._create_unverified_context()) as response:
                status, content = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, content = error.code, error.read()
        self.say(f'{"POST" if payload else "GET"} {self.base}{path} -> HTTP {status}')
        if status != expected:
            raise RuntimeError(f'Ожидался HTTP {expected}, получен {status}: {content[:200]!r}')
        return json.loads(content) if path != '/' else content

    def ready(self):
        last_error = None
        for _ in range(40):
            try:
                health = self.request('/health')
                if health.get('status') == 'ok' and health.get('db') is True:
                    return
            except (OSError, ValueError, RuntimeError) as error:
                last_error = error
            time.sleep(2)
        raise RuntimeError(f'Стек не готов: {last_error}')

    def backend_id(self):
        value = self.compose('ps', '-aq', 'backend').stdout.strip()
        if not value:
            raise RuntimeError('Контейнер backend не найден')
        return value

    def inspect_state(self):
        self.run(['docker', 'inspect', self.backend_id(), '--format',
                  'status={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} '
                  'exit={{.State.ExitCode}} oom={{.State.OOMKilled}}'])

    @contextmanager
    def restore(self, *, recreate=False):
        try:
            yield
        finally:
            self.say('\nВОССТАНОВЛЕНИЕ штатной конфигурации демонстрационного проекта:')
            arguments = ['up', '-d', '--wait', '--wait-timeout', '180']
            if recreate:
                arguments += ['--force-recreate', 'db', 'backend']
            self.compose(*arguments)
            self.ready()

    def start(self):
        self.run(['docker', '--version'])
        self.run(['docker', 'compose', 'version'])
        self.run(['docker', 'buildx', 'version'])
        self.run(['docker', 'info', '--format', 'Docker server: {{.ServerVersion}}'])
        if not self.args.basic:
            memory = self.run(['docker', 'info', '--format', '{{json .MemoryLimit}}']).stdout.strip()
            if memory != 'true':
                raise RuntimeError('Docker не подтверждает поддержку memory limit; для основного прогона используй --basic.')
        self.run(['sh', 'nginx/generate-cert.sh'], tail=4)
        self.compose('config', '--quiet')
        if not self.args.skip_build:
            self.compose('--progress', 'plain', 'build', timeout=2400, tail=25)
        self.compose('up', '-d', '--no-build', '--wait', '--wait-timeout', '180')
        self.ready()
        self.compose('ps', '-a')

    def api(self):
        self.say(json.dumps(self.request('/health'), indent=2))
        created = self.request('/api/notes', {'title': 'Практика 2: сохранность данных',
                                            'body': datetime.now().astimezone().isoformat()}, expected=201)
        self.note_id = int(created['id'])
        self.say(json.dumps(self.request(f'/api/notes/{self.note_id}'), ensure_ascii=False, indent=2))
        notes = self.request('/api/notes')
        if not any(note['id'] == self.note_id for note in notes):
            raise RuntimeError('Созданная заметка отсутствует в списке')
        self.say(f'В списке {len(notes)} заметок. Создана и прочитана заметка ID={self.note_id}.')
        html = self.request('/')
        if b'id="app"' not in html:
            raise RuntimeError('Не найдена HTML-страница приложения')
        self.say(f'Frontend HTML: {len(html)} bytes, найден id="app".')
        self.say(f'Открой в браузере Windows https://{self.args.host}:18443 и сделай скриншот страницы с заметкой.')

    def runtime(self):
        self.compose('ps', '-a')
        self.compose('logs', '--no-color', '--tail=12', 'backend', 'db', 'nginx')
        container = self.backend_id()
        result = self.run(['docker', 'inspect', container, '--format',
                           '{"User":{{json .Config.User}},"Cmd":{{json .Config.Cmd}},'
                           '"Readonly":{{json .HostConfig.ReadonlyRootfs}},"Memory":{{.HostConfig.Memory}},'
                           '"NanoCPUs":{{.HostConfig.NanoCpus}}}'])
        config = json.loads(result.stdout)
        if (config['User'] not in ('app', '10001') or config['Cmd'] != ['/app/notes']
                or config['Readonly'] is not True or config['Memory'] != 268435456
                or config['NanoCPUs'] != 1000000000):
            raise RuntimeError('Фактические настройки backend отличаются от требований практики.')
        ids = self.compose('ps', '-q').stdout.split()
        if not ids:
            raise RuntimeError('Нет работающих контейнеров демонстрационного проекта')
        self.run(['docker', 'stats', '--no-stream', *ids])
        self.compose('top', 'backend')
        self.compose('exec', '-T', 'backend', 'id')
        self.compose('exec', '-T', 'backend', 'sh', '-c',
                     'tr "\\000" " " < /proc/1/cmdline; echo; grep -E "^(Name|Pid|PPid):" /proc/1/status')

    def tls(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.http_port, timeout=8)
        try:
            connection.request('GET', '/')
            response = connection.getresponse()
            location = response.getheader('Location', '')
            self.say(f'HTTP redirect: {response.status}, Location: {location}')
            if response.status != 301 or not location.startswith('https://') or ':18443/' not in location:
                raise RuntimeError('HTTP -> HTTPS redirect не соответствует настройкам')
        finally:
            connection.close()
        result = self.run(['openssl', 's_client', '-connect', '127.0.0.1:18443',
                           '-servername', 'localhost', '-showcerts'], check=False, timeout=15, tail=18)
        if 'BEGIN CERTIFICATE' not in result.stdout:
            raise RuntimeError('Сервер не предоставил TLS-сертификат')
        self.run(['openssl', 'x509', '-in', 'nginx/ssl/server.crt', '-noout', '-subject', '-issuer', '-dates'])
        self.say('Самоподписанный сертификат учебного стенда: ошибка доверия CA ожидаема.')

    def persistence(self):
        self.say(f'Проверяем сохранность заметки ID={self.note_id} после down/up.')
        self.run(['docker', 'volume', 'ls', '--filter', f'label=com.docker.compose.project={PROJECT}'])
        with self.restore():
            self.compose('down')
        note = self.request(f'/api/notes/{self.note_id}')
        self.say(json.dumps(note, ensure_ascii=False, indent=2))
        if note['id'] != self.note_id:
            raise RuntimeError('Заметка не сохранилась')

    def cache(self):
        for attempt in (1, 2):
            started = time.monotonic()
            result = self.compose('--progress', 'plain', 'build', 'backend', timeout=1800, tail=16)
            if attempt == 2 and 'CACHED' not in result.stdout.upper():
                raise RuntimeError('Во второй сборке не найдено CACHED; проверь полный build log.')
            self.say(f'Сборка {attempt}: {time.monotonic() - started:.2f} s; '
                     f'CACHED-строк: {result.stdout.upper().count("CACHED")}')
        self.run(['docker', 'image', 'ls', '--filter', 'reference=devops-notes-*'])
        self.run(['docker', 'image', 'history', 'devops-notes-api:local'])
        self.run(['docker', 'system', 'df'])
        self.say('Кэш заранее не очищается; обе сборки могут быть тёплыми. Время — фактическое.')

    def wrong_database(self):
        with self.restore():
            self.compose('up', '-d', '--no-deps', 'backend', override='wrong-host.yml')
            deadline = time.monotonic() + 80
            while time.monotonic() < deadline:
                state = self.run(['docker', 'inspect', self.backend_id(), '--format',
                                  '{{if .State.Health}}{{.State.Health.Status}}{{end}}']).stdout.strip()
                if state == 'unhealthy':
                    break
                time.sleep(5)
            self.compose('ps', '-a')
            self.compose('logs', '--no-color', '--tail=18', 'backend')
            self.inspect_state()
            health = self.request('/health', expected=503)
            self.say(json.dumps(health, indent=2))
            if state != 'unhealthy':
                raise RuntimeError('Backend ещё не перешёл в unhealthy')
            self.pause('Сделай скриншот ошибки localhost, unhealthy и HTTP 503; далее скрипт восстановит backend.')
        self.compose('ps', '-a')

    def race(self):
        with self.restore(recreate=True):
            self.compose('up', '-d', '--force-recreate', 'db', 'backend', override='startup-race.yml')
            time.sleep(6)
            self.compose('ps', '-a')
            logs = self.compose('logs', '--no-color', '--tail=20', 'backend', 'db')
            self.compose('exec', '-T', 'backend', '/app/healthcheck', check=False)
            if 'database not ready at startup' not in logs.stdout:
                raise RuntimeError('Сообщение о гонке не зафиксировано; повтори демонстрацию на этой VM.')
            self.pause('Сделай скриншот старта backend до готовности БД; затем вернём service_healthy.')
        self.compose('ps', '-a')

    def oom(self):
        with self.restore():
            self.compose('up', '-d', '--no-deps', 'backend', override='low-memory.yml')
            self.run(['docker', 'inspect', self.backend_id(), '--format', 'Memory limit: {{.HostConfig.Memory}} bytes'])
            self.say('64 MiB сами по себе не обязаны вызвать OOM; запускаем отдельный memory-probe.')
            image = self.run(['docker', 'inspect', self.backend_id(), '--format', '{{.Image}}']).stdout.strip()
            name = PROJECT + '-oom-' + str(time.time_ns())
            since = str(int(time.time()))
            try:
                self.run(['docker', 'run', '--name', name, '--label', 'practice2.demo=memory-probe',
                          '--label', f'com.docker.compose.project={PROJECT}', '--memory=64m', '--memory-swap=64m',
                          '--cpus=1', '--restart=no', '-e', 'ENABLE_MEMORY_PROBE=1', image,
                          '/app/notes', 'memory-probe'], check=False, timeout=45)
                self.run(['docker', 'ps', '-a', '--filter', f'name=^/{name}$'])
                self.run(['docker', 'logs', name])
                result = self.run(['docker', 'inspect', name, '--format', '{{json .State}}'])
                state = json.loads(result.stdout)
                self.run(['docker', 'events', '--since', since, '--until', str(int(time.time()) + 1),
                          '--filter', f'container={name}'], timeout=10)
                if state['ExitCode'] != 137 or state['OOMKilled'] is not True:
                    raise RuntimeError('OOM не подтверждён: нужны одновременно ExitCode=137 и OOMKilled=true.')
                self.pause('Сделай скриншот ExitCode=137, OOMKilled=true и событий oom/die.')
            finally:
                # This uniquely named diagnostic container has no volumes and no user data.
                self.run(['docker', 'rm', '-f', name], check=False)
        self.inspect_state()

    def graceful(self):
        container = self.backend_id()
        self.compose('top', 'backend')
        since = str(int(time.time()))
        with self.restore():
            self.compose('stop', 'backend')
            logs = self.run(['docker', 'logs', '--since', since, container])
            result = self.run(['docker', 'inspect', container, '--format', 'exit={{.State.ExitCode}} oom={{.State.OOMKilled}}'])
            if 'SIGTERM received, shutting down gracefully' not in logs.stdout or 'server stopped' not in logs.stdout:
                raise RuntimeError('Не найдены сообщения о корректном завершении')
            if result.stdout.strip() != 'exit=0 oom=false':
                raise RuntimeError('Контейнер завершился нештатно')
            self.pause('Сделай скриншот SIGTERM, server stopped и exit=0; далее backend запустится снова.')
        self.compose('ps', '-a')

    def compare_images(self):
        self.run(['docker', 'build', '--progress=plain', '-f', 'backend/Dockerfile.bad',
                  '-t', 'practice2-bad:demo', 'backend'], timeout=2400, tail=18)
        for image in ('devops-notes-api:local', 'practice2-bad:demo'):
            self.run(['docker', 'image', 'inspect', image, '--format',
                      'Image={{index .RepoTags 0}} Bytes={{.Size}} User={{json .Config.User}} '
                      'Cmd={{json .Config.Cmd}} Healthcheck={{json (index .Config "Healthcheck")}}'])
        self.say('Плохой образ содержит компилятор/исходники, root и shell CMD. Его контейнер не запускается.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--auto', action='store_true', help='Не ждать Enter между скриншотами')
    parser.add_argument('--basic', action='store_true', help='Пропустить поломки, OOM и остановку backend')
    parser.add_argument('--skip-build', action='store_true', help='Пропустить первоначальную сборку всех образов')
    parser.add_argument('--compare-images', action='store_true', help='Также собрать большой учебный Dockerfile.bad')
    parser.add_argument('--stop', action='store_true', help='Остановить только practice2-screens; сохранить volume')
    parser.add_argument('--host', default='<IP_ЭТОЙ_VM>', help='IP VM для подсказки адреса браузера')
    args = parser.parse_args()
    if not args.auto and not args.stop and not sys.stdin.isatty():
        parser.error('Для интерактивного запуска нужен терминал; для запуска без пауз используй --auto.')
    for tool in ('docker', 'openssl', 'sh'):
        if not shutil.which(tool):
            parser.error(f'Не найдена команда {tool}; установи её до запуска.')
    demo = Demo(Path(__file__).resolve().parents[1], args)
    try:
        if args.stop and not demo.env_file.exists():
            demo.say('Демонстрационный env отсутствует: ни один стек не остановлен.')
            return
        demo.setup_env()
        if args.stop:
            demo.compose('down')
            demo.say('Демонстрационный стек остановлен. Volume и пароль сохранены.')
            return
        sections = [(1, 'Сборка и запуск четырёх сервисов', demo.start),
                    (2, 'Health, API и страница приложения', demo.api),
                    (3, 'Диагностика, ресурсы, non-root и PID 1', demo.runtime),
                    (4, 'TLS и HTTP -> HTTPS', demo.tls),
                    (5, 'Сохранность данных после пересоздания', demo.persistence),
                    (6, 'Build cache, слои и место на диске', demo.cache)]
        if not args.basic:
            sections += [(7, 'Неверный адрес БД и восстановление', demo.wrong_database),
                         (8, 'Гонка готовности и service_healthy', demo.race),
                         (9, 'Лимит 64 MiB и настоящий OOM', demo.oom),
                         (10, 'Graceful shutdown и восстановление', demo.graceful)]
        if args.compare_images:
            sections += [(11, 'Сравнение multi-stage и плохого образа', demo.compare_images)]
        for number, title, function in sections:
            demo.section(number, title, function)
        demo.say(f'Готово. Реальные логи: {demo.output}')
        demo.say(f'Стек оставлен запущенным: https://{args.host}:18443')
        demo.say('Остановка с сохранением данных: bash scripts/practice2-demo.sh --stop')
    except (Exception, KeyboardInterrupt) as error:
        demo.say(f'\nFAIL: {error or "Демонстрация прервана пользователем"}')
        demo.say(f'Логи уже выполненных шагов: {demo.output}')
        demo.say('Повтори запуск после устранения ошибки. PASS печатается только после выполненных проверок.')
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
