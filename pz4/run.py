#!/usr/bin/env python3
"""Run practice 4 from ansible-control; keep private runtime files outside Git."""
import argparse
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys

TAGS = ['notes-api:v1', 'notes-web:v1', 'notes-nginx:v1',
        'notes-api:v2', 'notes-web:v2', 'notes-nginx:v2', 'postgres:16']


def utf8_environment(environ):
    return dict(environ, LANG='C.UTF-8', LC_ALL='C.UTF-8',
                PYTHONUTF8='1', PYTHONIOENCODING='utf-8')


def configure_console():
    # Changing child env alone cannot fix Python's already selected argv/path codec.
    if sys.getfilesystemencoding().lower().replace('-', '') != 'utf8':
        os.execve(sys.executable, [sys.executable, '-X', 'utf8', *sys.argv], utf8_environment(os.environ))
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')


def check_encoding():
    print('Проверка UTF-8: Привет! Русский текст должен читаться без искажений.')
    result = subprocess.run([sys.executable, '-c', "print('Дочерний процесс: проверка кириллицы.')"],
                            env=utf8_environment(os.environ), capture_output=True,
                            encoding='utf-8', errors='strict', check=True)
    print(result.stdout, end='')


def private_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        stream.write(data)
    path.chmod(0o600)


def changed_tasks_from_log(content):
    """Read only task headings and changed hosts; never echo result payloads."""
    current = None
    found = []
    for line in content.splitlines():
        line = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', line)
        heading = re.match(r'^(TASK|RUNNING HANDLER) \[(.*?)\]\s*\*+\s*$', line)
        if heading:
            current = heading.group(2)
        changed = re.match(r'^changed: \[([^\]]+)\]', line)
        if current and changed:
            item = {'task': current, 'host': changed.group(1)}
            if item not in found:
                found.append(item)
    return found


def diagnose_last(workspace):
    reports = Path(workspace).expanduser() / 'reports'
    logs = list(reports.glob('*/*.txt'))
    if not logs:
        raise RuntimeError(f'Нет логов в {reports}. Укажи каталог запуска через --workspace.')
    latest = max(logs, key=lambda path: path.stat().st_mtime_ns)
    tasks = changed_tasks_from_log(latest.read_text(encoding='utf-8', errors='replace'))
    print(f'Last log: {latest}')
    if not tasks:
        print('No changed tasks found in this log.')
    for item in tasks:
        print(f'CHANGED [{item["host"]}]: {item["task"]}')


def verify_recap(report, *, unchanged=False, changed=False):
    hosts = report.get('hosts', {})
    required = {'changed', 'failures', 'unreachable'}
    if any(not isinstance(item, dict) or not required.issubset(item)
           or any(type(item[key]) is not int or item[key] < 0 for key in required)
           for item in hosts.values()):
        raise RuntimeError('Recap содержит неполные или некорректные счётчики.')
    if not hosts or any(item.get('failures', 0) or item.get('unreachable', 0) for item in hosts.values()):
        raise RuntimeError('Ansible recap отсутствует или содержит ошибки/недоступные хосты.')
    count = sum(item.get('changed', 0) for item in hosts.values())
    if unchanged and count != 0:
        details = '; '.join(f'{item["host"]}: {item["task"]}' for item in report.get('changed_tasks', []))
        raise RuntimeError(f'Повторный запуск не идемпотентен: changed={count}. '
                           + (f'Задачи: {details}. ' if details else '')
                           + 'Результат не засчитан. Диагностика: --diagnose-last.')
    if changed and count == 0:
        raise RuntimeError('Ожидалось реальное изменение, но Ansible сообщил changed=0.')
    return count


def frontend_context(source, target, version, *, allowed_root):
    target, allowed_root = Path(target), Path(allowed_root).resolve()
    if target.resolve() == allowed_root or allowed_root not in target.resolve().parents:
        raise ValueError('Build context resolves outside the PZ4 workspace; nothing was deleted.')
    if target.exists():
        # Delete only this known build context inside the private PZ4 workspace.
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('node_modules', 'dist', '.git', '.env*'))
    index = target / 'index.html'
    content, count = re.subn(r'(<h1\b[^>]*>).*?(</h1>)',
                            lambda match: match[1] + f'Практика 4 · {version}' + match[2],
                            index.read_text(encoding='utf-8'), count=1, flags=re.S)
    if count != 1:
        raise ValueError('Не найден заголовок frontend; исходный проект не менялся.')
    index.write_text(content, encoding='utf-8')
    (target / 'public').mkdir(exist_ok=True)
    (target / 'public/version.txt').write_text(version + '\n')


class Runner:
    def __init__(self, repo, args):
        self.repo, self.args = Path(repo).resolve(), args
        self.work = Path(args.workspace).expanduser().resolve()
        if self.work == self.repo or self.repo in self.work.parents:
            raise ValueError('Рабочий каталог с секретами должен быть вне Git-репозитория, например ~/pz4.')
        self.work.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.reports = self.work / 'reports' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.reports.mkdir(parents=True, mode=0o700)
        self.env = dict(utf8_environment(os.environ), ANSIBLE_CONFIG=str(self.work / 'ansible.cfg'),
                        ANSIBLE_FORCE_COLOR='0', ANSIBLE_STDOUT_CALLBACK='default',
                        ANSIBLE_CALLBACKS_ENABLED='pz4_report', ANSIBLE_LOAD_CALLBACK_PLUGINS='1',
                        ANSIBLE_COLLECTIONS_PATH=str(self.work / 'collections'))
        self.playbook = 'ansible-playbook'
        self.galaxy = 'ansible-galaxy'
        self.vault = 'ansible-vault'
        self.docker = ['docker']
        self.sequence = 0
        self.report_rows = []

    def write_report(self, status='Выполнение продолжается'):
        rows = ['# Практика 4: фактические результаты', '', f'Статус: **{status}**',
                f'Целевой хост: `{self.args.user}@{self.args.host}`.',
                'В таблице только успешно завершённые шаги с проверенными recap-счётчиками.', '',
                '| Шаг | changed | failed / unreachable | Лог |', '| --- | ---: | --- | --- |']
        rows.extend(f'| {title} | {count} | 0 / 0 | [{filename}]({filename}) |'
                    for title, count, filename in self.report_rows)
        rows += ['', '## Что приложить вручную', '',
                 '- ФИО и группу, если это требуется преподавателю.',
                 '- Скриншот ping/pong и нулевого повторного recap.',
                 '- Скриншоты страницы v2 и страницы v1 после отката.',
                 '- Скриншот root:root 0600 из финального inspect.',
                 '', 'Краткие ответы на контрольные вопросы: `~/pz4/answers.md`.',
                 'Содержимое Vault, приватных ключей и env в отчёт не включено.', '']
        private_write(self.reports / 'REPORT.md', '\n'.join(rows))

    def run(self, command, *, log=None, capture=False, check=True):
        print('$ ' + shlex.join(str(part) for part in command), flush=True)
        if capture:
            result = subprocess.run(command, cwd=self.work, env=self.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace')
        else:
            output = []
            with subprocess.Popen(command, cwd=self.work, env=self.env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                                  errors='replace', bufsize=1) as process:
                stream = open(log, 'w', encoding='utf-8') if log else None
                try:
                    for line in process.stdout:
                        print(line, end='', flush=True)
                        output.append(line)
                        if stream:
                            stream.write(line)
                            stream.flush()
                    code = process.wait()
                finally:
                    if stream:
                        stream.close()
            result = subprocess.CompletedProcess(command, code, ''.join(output), '')
        if check and result.returncode:
            if result.stderr:
                print(result.stderr, file=sys.stderr)
            raise RuntimeError(f'Команда завершилась с кодом {result.returncode}: {command[0]}')
        return result

    def pause(self, text='Сделай скриншот результата.'):
        print('\n' + text, flush=True)
        if not self.args.auto:
            input('Enter — продолжить; Ctrl+C — остановить: ')

    def files(self):
        source = self.repo / 'pz4'
        for folder in ('playbooks', 'templates', 'callback_plugins'):
            shutil.copytree(source / folder, self.work / folder, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        for name in ('ansible.cfg', 'requirements.yml', 'answers.md'):
            shutil.copyfile(source / name, self.work / name)
        settings_file = self.work / 'vars/settings.yml'
        if settings_file.exists():
            settings = json.loads(settings_file.read_text(encoding='utf-8'))
        else:
            settings = {'app_dir': '/opt/devops-stack-pz4', 'project_name': 'pz4-devops-stack',
                        'app_https_port': 8443, 'app_http_port': 18084, 'demo_dir': '/tmp/idempotency-demo',
                        'image_tag': 'v1', 'app_mode': 'production'}
        if self.args.port:
            settings['app_https_port'] = self.args.port
        if self.args.app_dir:
            settings['app_dir'] = self.args.app_dir
        private_write(settings_file, json.dumps(settings, indent=2) + '\n')
        self.settings = settings

    def tools(self):
        for command in ('ssh', 'ssh-keygen', 'ssh-copy-id', 'docker', 'openssl'):
            if not shutil.which(command):
                raise RuntimeError(f'На control node отсутствует {command}. Установи её и повтори запуск.')
        existing = shutil.which('ansible-playbook')
        version = self.run([existing, '--version'], capture=True) if existing else None
        match = re.search(r'core (\d+)\.(\d+)', version.stdout) if version else None
        if not match or tuple(map(int, match.groups())) < (2, 17):
            if sys.version_info < (3, 11):
                raise RuntimeError('Для автоустановки Ansible нужен Python >=3.11 (Debian 12/13).')
            venv = self.work / '.venv'
            if not (venv / 'bin/pip').exists():
                result = self.run([sys.executable, '-m', 'venv', str(venv)], check=False)
                if result.returncode:
                    self.run(['sudo', 'apt-get', 'update'])
                    self.run(['sudo', 'apt-get', 'install', '-y', 'python3-venv'])
                    self.run([sys.executable, '-m', 'venv', str(venv)])
            self.run([str(venv / 'bin/python'), '-m', 'pip', 'install', 'ansible-core>=2.19,<2.20'])
            self.playbook, self.galaxy, self.vault = [str(venv / 'bin' / name)
                                                   for name in ('ansible-playbook', 'ansible-galaxy', 'ansible-vault')]
        manifest = self.work / 'collections/ansible_collections/community/docker/MANIFEST.json'
        if not manifest.exists() or json.loads(manifest.read_text(encoding='utf-8'))['collection_info']['version'] != '5.4.1':
            self.run([self.galaxy, 'collection', 'install', '-r', 'requirements.yml', '-p', 'collections'])

    def access(self):
        if not re.fullmatch(r'[A-Za-z0-9.-]+', self.args.host) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', self.args.user):
            raise ValueError('Неверные IP/имя SSH-пользователя.')
        target = f'{self.args.user}@{self.args.host}'
        existing = self.run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
                             '-o', 'ConnectTimeout=10', target, 'true'], capture=True, check=False)
        if existing.returncode == 0:
            private_write(self.work / 'inventory.ini', '[web]\nweb-server-1 '
                          f'ansible_host={self.args.host} ansible_user={self.args.user}\n')
            return
        key = self.work / '.ssh/id_ed25519'
        key.parent.mkdir(mode=0o700, exist_ok=True)
        if not key.exists():
            self.run(['ssh-keygen', '-t', 'ed25519', '-N', '', '-C', 'practice4-control', '-f', str(key)])
        probe = self.run(['ssh', '-i', str(key), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                          '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', target, 'true'],
                         capture=True, check=False)
        if probe.returncode:
            print('Настройка SSH без пароля. Введи SSH-пароль пользователя целевой VM при запросе.')
            self.run(['ssh-copy-id', '-i', str(key) + '.pub', '-o', 'StrictHostKeyChecking=accept-new',
                      '-o', 'ConnectTimeout=10', target])
        private_write(self.work / 'inventory.ini', '[web]\nweb-server-1 '
                      f'ansible_host={self.args.host} ansible_user={self.args.user} '
                      f'ansible_ssh_private_key_file="{key}"\n')

    def secrets(self):
        vault_file, password_file = self.work / 'vars/vault.yml', self.work / '.vault_pass.txt'
        if vault_file.exists():
            if not password_file.exists():
                raise RuntimeError('Vault существует, но пароль Vault потерян. Не создаём другой пароль для существующей БД.')
            if not vault_file.read_text(encoding='utf-8').startswith('$ANSIBLE_VAULT;'):
                raise RuntimeError('vars/vault.yml должен быть зашифрован; открытые секреты не перезаписываются автоматически.')
            password_file.chmod(0o600)
            vault_file.chmod(0o600)
            return
        if not password_file.exists():
            private_write(password_file, secrets.token_hex(24) + '\n')
        sudo_password = getpass.getpass(f'Пароль sudo пользователя {self.args.user} на {self.args.host} (Enter при NOPASSWD): ')
        data = json.dumps({'vault_db_password': secrets.token_hex(24), 'ansible_become_password': sudo_password})
        vault_file.parent.mkdir(exist_ok=True)
        result = subprocess.run([self.vault, 'encrypt', '--output', str(vault_file)], cwd=self.work,
                                env=self.env, input=data, text=True, encoding='utf-8', errors='replace',
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode:
            raise RuntimeError('Не удалось создать Ansible Vault. Проверь ansible-vault и его настройки.')
        vault_file.chmod(0o600)
        print('Секреты созданы и зашифрованы в ~/pz4/vars/vault.yml; их значения не выводятся.')

    def play(self, filename, title, *, extra=None, unchanged=False, changed=False, check=False, pause=True):
        self.sequence += 1
        prefix = self.reports / f'{self.sequence:02d}-{Path(filename).stem}'
        stats = prefix.with_suffix('.json')
        self.env['PZ4_STATS_FILE'] = str(stats)
        print('\n' + '=' * 76 + '\n' + title + '\n' + '=' * 76, flush=True)
        command = [self.playbook, 'playbooks/' + filename]
        if extra:
            extra_file = prefix.with_suffix('.vars.json')
            private_write(extra_file, json.dumps(extra))
            command += ['-e', '@' + str(extra_file)]
        if check:
            command += ['--check', '--diff']
        self.run(command, log=prefix.with_suffix('.txt'))
        if not stats.exists():
            raise RuntimeError('Callback не сохранил recap; без него changed=0 не засчитывается.')
        report = json.loads(stats.read_text(encoding='utf-8'))
        # Also works with an older installed callback that saved counters only.
        if not report.get('changed_tasks'):
            report['changed_tasks'] = changed_tasks_from_log(prefix.with_suffix('.txt').read_text(encoding='utf-8'))
        count = verify_recap(report, unchanged=unchanged, changed=changed)
        self.report_rows.append((title, count, prefix.name + '.txt'))
        self.write_report()
        print(f'ПРОВЕРЕНО: changed={count}, failed=0, unreachable=0. Лог: {prefix.name}.txt')
        if pause:
            self.pause()
        return report

    def images(self):
        if self.run(['docker', 'info'], capture=True, check=False).returncode:
            self.run(['sudo', '-v'])
            self.docker = ['sudo', 'docker']
            self.run(self.docker + ['info'], capture=True)
        manifest = self.work / 'vars/images.yml'
        archive = self.work / 'artifacts/images.tar'
        if manifest.exists() and archive.exists() and not self.args.rebuild:
            print('Повторно используем готовый архив v1/v2. Для осознанной пересборки: --rebuild.')
            return
        nginx_context = self.work / 'build/nginx'
        shutil.copytree(self.repo / 'nginx', nginx_context, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('ssl', '.git', '.env*'))
        self.run(['sh', str(nginx_context / 'generate-cert.sh')])
        self.run(self.docker + ['build', '--progress=plain', '--build-arg', 'APP_VERSION=v1', '-t', 'notes-api:v1',
                                str(self.repo / 'backend')])
        for tag in ('v1', 'v2'):
            context = self.work / 'build' / ('frontend-' + tag)
            context.parent.mkdir(exist_ok=True)
            frontend_context(self.repo / 'frontend', context, tag, allowed_root=self.work)
            self.run(self.docker + ['build', '--progress=plain', '--build-arg', 'APP_VERSION=' + tag,
                                    '-t', 'notes-web:' + tag, str(context)])
        self.run(self.docker + ['build', '--progress=plain', '--secret', f'id=cert_key,src={nginx_context}/ssl/server.key',
                                '--secret', f'id=cert_crt,src={nginx_context}/ssl/server.crt',
                                '-t', 'notes-nginx:v1', str(nginx_context)])
        for component in ('api', 'nginx'):
            self.run(self.docker + ['tag', f'notes-{component}:v1', f'notes-{component}:v2'])
        self.run(self.docker + ['pull', 'postgres:16'])
        records = []
        for tag in TAGS:
            value = self.run(self.docker + ['image', 'inspect', '--format', '{{.Id}}', tag], capture=True).stdout.strip()
            records.append({'tag': tag, 'id': value})
        archive.parent.mkdir(exist_ok=True)
        print('$ docker save ... > ' + str(archive), flush=True)
        partial = archive.with_suffix('.tar.partial')
        try:
            fd = os.open(partial, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                result = subprocess.run(self.docker + ['save', *TAGS], stdout=stream, cwd=self.work)
            if result.returncode:
                raise RuntimeError('docker save не удался; прежний готовый архив сохранён')
            partial.replace(archive)
            archive.chmod(0o600)
        finally:
            partial.unlink(missing_ok=True)
        private_write(manifest, json.dumps({'pz4_image_manifest': records}, indent=2) + '\n')

    def port(self):
        report = self.play('00-preflight.yml', 'Проверка Docker и порта HTTPS', pause=False)
        busy = report['data'].get('pz4_busy_containers', [])
        if not busy:
            return
        print(f'Порт {self.settings["app_https_port"]} уже занят:')
        for item in busy:
            print(f'  {item["name"]}: {item["ports"]}')
        if self.args.auto or input('Временно остановить ТОЛЬКО эти контейнеры, сохранив данные? [y/N]: ').lower() != 'y':
            raise RuntimeError('Порт не освобождён. Можно повторить с --port 28443; отклонение от порта задания будет явно указано.')
        path = self.work / '.paused-containers.json'
        previous = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        selected = {item['id']: item for item in previous + busy}
        private_write(path, json.dumps(list(selected.values()), indent=2))
        self.play('00-pause-port.yml', 'Приостановка выбранных владельцев порта через Ansible',
                  extra={'pz4_pause_containers': busy}, pause=False)

    def deploy(self, tag, title, *, unchanged=False, extra=None, changed=False):
        return self.play('03-deploy-stack.yml', title, extra={'image_tag': tag, **(extra or {})},
                         unchanged=unchanged, changed=changed)

    def execute(self):
        self.files()
        self.tools()
        self.access()
        self.secrets()
        if self.args.cleanup:
            path = self.work / '.paused-containers.json'
            paused = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
            self.play('06-cleanup.yml', 'Остановка ПЗ4 без удаления БД и возврат старого входа',
                      extra={'pz4_pause_containers': paused}, pause=False)
            path.unlink(missing_ok=True)
            self.write_report('ПЗ4 остановлен; данные сохранены, прежние входы восстановлены')
            return
        self.sequence += 1
        self.run(['ansible' if self.playbook == 'ansible-playbook' else str(Path(self.playbook).with_name('ansible')),
                  'all', '-m', 'ping'], log=self.reports / '00-ping.txt')
        self.pause('Сделай скриншот SUCCESS / ping: pong.')
        if self.args.prepare_docker:
            self.play('00-prepare-docker.yml', 'Подготовка Docker на целевой VM')
        self.port()
        self.play('01-bad-idempotency.yml', 'Плохой плейбук: запуск 1', changed=True)
        self.play('01-bad-idempotency.yml', 'Плохой плейбук: запуск 2 — снова changed', changed=True)
        self.play('05-inspect.yml', 'Фактические дубликаты в файлах плохого примера')
        self.play('02-good-idempotency.yml', 'Исправление идемпотентности')
        self.play('02-good-idempotency.yml', 'Хороший плейбук: повторный запуск должен дать changed=0', unchanged=True)
        self.images()
        self.play('00-load-images.yml', 'Перенос готовых v1/v2 на VM через Ansible без registry')
        self.play('00-load-images.yml', 'Повторный перенос образов: changed=0', unchanged=True)
        self.deploy('v1', 'Первый деплой v1')
        self.deploy('v1', 'Повторный деплой v1: changed=0', unchanged=True)
        faults = ['stop_backend', 'delete_env', 'modify_compose', 'down'] if self.args.all_faults else ['stop_backend']
        for fault in faults:
            self.play('04-break-state.yml', 'Контролируемая поломка: ' + fault,
                      extra={'pz4_fault': fault}, changed=True)
            self.deploy('v1', 'Восстановление штатным плейбуком после ' + fault, changed=True)
            self.deploy('v1', 'Повторный запуск после восстановления: changed=0', unchanged=True)
        self.deploy('v2', 'Деплой v2: открой страницу и сними новый заголовок', changed=True)
        self.deploy('v2', 'Повторный v2: changed=0', unchanged=True)
        self.deploy('v1', 'Откат на v1 без пересборки и нового коммита', changed=True)
        self.deploy('v1', 'Повторный откат: changed=0', unchanged=True)
        self.deploy('v1', 'Изменение app_mode — handler реально перезапускает nginx', extra={'app_mode': 'maintenance'}, changed=True)
        self.deploy('v1', 'Без изменения app_mode handler не запускается', extra={'app_mode': 'maintenance'}, unchanged=True)
        self.deploy('v1', 'Возврат production', changed=True)
        self.play('03-deploy-stack.yml', 'Check mode: предсказать изменение без применения',
                  extra={'image_tag': 'v1', 'app_mode': 'maintenance'}, check=True, changed=True)
        self.deploy('v1', 'После check mode production не изменён: changed=0', unchanged=True)
        self.play('05-inspect.yml', 'Финальные доказательства: env root:root 0600 и работающий стек')
        self.write_report('Все шаги выбранного сценария успешно выполнены')
        print(f'\nПрактика пройдена. URL: https://{self.args.host}:{self.settings["app_https_port"]}')
        print(f'Логи и реальные recap: {self.reports}')
        print(f'Черновик отчёта с фактическими результатами: {self.reports}/REPORT.md')
        print('Стек оставлен запущенным. Возврат прежнего входа: bash scripts/practice4.sh --cleanup')


def main():
    configure_console()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-encoding', action='store_true', help='Проверить UTF-8 без SSH, Docker и изменений на VM')
    parser.add_argument('--diagnose-last', action='store_true', help='Показать changed-задачи последнего лога без запуска плейбуков')
    parser.add_argument('--host', default='192.168.0.170')
    parser.add_argument('--user', default='devops')
    parser.add_argument('--workspace', default=str(Path.home() / 'pz4'))
    parser.add_argument('--port', type=int)
    parser.add_argument('--app-dir')
    parser.add_argument('--auto', action='store_true')
    parser.add_argument('--all-faults', action='store_true')
    parser.add_argument('--prepare-docker', action='store_true')
    parser.add_argument('--rebuild', action='store_true')
    parser.add_argument('--cleanup', action='store_true')
    args = parser.parse_args()
    if args.check_encoding:
        check_encoding()
        return
    if args.diagnose_last:
        try:
            diagnose_last(args.workspace)
        except Exception as error:
            parser.exit(1, f'{error}\n')
        return
    if os.name != 'posix':
        parser.error('Запускай на ansible-control под Linux, не в PowerShell.')
    if not args.auto and not args.cleanup and not sys.stdin.isatty():
        parser.error('Для пауз нужен терминал. Режим без пауз: --auto.')
    runner = None
    try:
        runner = Runner(Path(__file__).resolve().parents[1], args)
        runner.execute()
    except (Exception, KeyboardInterrupt) as error:
        if runner is not None:
            runner.write_report('Выполнение остановлено; завершены только перечисленные шаги')
        print(f'\nFAIL: {error or "Прервано пользователем"}', file=sys.stderr)
        print('Исправь причину и повтори запуск. Секреты/образы/БД сохраняются; логи — в ~/pz4/reports.', file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
