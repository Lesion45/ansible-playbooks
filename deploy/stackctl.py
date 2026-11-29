#!/usr/bin/python3
"""Root-side deployment controller. Installed with fixed, root-owned Compose files."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import ssl
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.request

TAG = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}')
MODES = ('stable', 'canary', 'blue', 'green')
PORTS = {'stable': (8443, 8080), 'blue': (9443, 9080), 'green': (9445, 9081), 'canary': (8444, 0)}


def validate_request(request, config):
    if request.get('registry') != config['registry'] or request.get('registry_image') != config['registry_image']:
        raise ValueError('Request does not match the configured GitLab registry/project')
    if not TAG.fullmatch(request.get('tag', '')):
        raise ValueError('Invalid image tag')
    if not re.fullmatch(r'[A-Za-z0-9_.@+-]+', request.get('registry_user', '')):
        raise ValueError('Invalid registry user')


def read_bundle(path, uid):
    # No extraction: reject links, duplicate names and any unexpected member.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_size > 1024 * 1024:
            raise ValueError('Invalid request file owner/type/size')
        result = {}
        with tarfile.open(fileobj=source) as archive:
            for member in archive:
                if (member.name not in ('request.json', 'db_password', 'registry_password')
                        or member.name in result or not member.isfile() or member.size > 65536):
                    raise ValueError('Invalid request archive member')
                result[member.name] = archive.extractfile(member).read().decode('utf-8')
    if set(result) != {'request.json', 'db_password', 'registry_password'}:
        raise ValueError('Incomplete release request')
    return json.loads(result['request.json']), result['db_password'], result['registry_password']


def atomic_write(path, content, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as output:
            output.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Controller:
    def __init__(self, config):
        self.config = config
        self.root = Path(config.get('root', '/opt/devops-stack'))
        self.templates = Path(config.get('templates', '/usr/local/lib/devops-stack'))
        self.prefix = 'devops-stack'

    def run(self, args, **kwargs):
        return subprocess.run(args, check=True, **kwargs)

    def state(self, name):
        path = self.root / f'{name}.json'
        return json.loads(path.read_text()) if path.exists() else None

    def save(self, name, value):
        atomic_write(self.root / f'{name}.json', json.dumps(value, indent=2) + '\n')

    def compose(self, mode, *args, auth=None):
        project = self.prefix if mode == 'stable' else f'{self.prefix}-{mode}'
        compose_file = 'edge' if mode == 'edge' else 'canary' if mode == 'canary' else 'deploy'
        command = ['docker'] + (['--config', auth] if auth else [])
        command += ['compose', '--project-directory', str(self.root), '--env-file',
                    str(self.root / f'.{mode}.env'), '-p', project, '-f',
                    str(self.templates / f'docker-compose.{compose_file}.yml')]
        if mode in ('blue', 'green'):
            command += ['-f', str(self.templates / f'docker-compose.{mode}.yml')]
        return self.run(command + list(args))

    def network(self):
        name = f'{self.prefix}-bluegreen'
        exists = subprocess.run(['docker', 'network', 'inspect', name], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        if exists.returncode:
            self.run(['docker', 'network', 'create', name])

    def wait_health(self, mode, tag):
        port = 9440 if mode == 'edge' else PORTS[mode][0]
        for attempt in range(60):
            try:
                with urllib.request.urlopen(f'https://127.0.0.1:{port}/health', timeout=5,
                                            context=ssl._create_unverified_context()) as response:
                    health = json.load(response)
                    if (response.status == 200 and health.get('db') is True
                            and health.get('status') == 'ok' and response.headers.get('X-App-Version') == tag):
                        return
            except (OSError, ValueError):
                pass
            if attempt < 59:
                time.sleep(2)
        raise RuntimeError(f'{mode}: expected backend version/database not ready')

    def password(self, password):
        if not re.fullmatch(r'[A-Za-z0-9_~+/@:.-]{12,128}', password):
            raise ValueError('Use a 12-128 character URL-safe DB_PASSWORD; recommended: openssl rand -hex 24')
        path = self.root / '.db-password'
        if path.exists() and path.read_text() != password:
            raise ValueError('DB_PASSWORD differs from the existing database; use an explicit password migration')
        if not path.exists():
            atomic_write(path, password)

    def apply(self, request, password, registry_password, mode):
        validate_request(request, self.config)
        if mode == 'promote-canary':
            canary = self.state('canary-current')
            if not canary or canary['tag'] != request['tag']:
                raise ValueError('Canary tag changed; test the candidate before promoting')
            self.wait_health('canary', request['tag'])
            self.apply(request, password, registry_password, 'stable')
            self.compose('canary', 'down')  # never -v: retain database volumes
            return
        if mode not in MODES:
            raise ValueError('Invalid deployment mode')
        active = self.state('bg-active')
        if mode in ('blue', 'green') and active and active['color'] == mode:
            raise ValueError('Deploy to the inactive blue/green color')
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.password(password)
        if mode in ('blue', 'green'):
            self.network()
        if mode == 'canary' and not self.state('stable-current'):
            raise ValueError('Deploy a stable release before creating a canary')
        # The proxy configuration is installed by Ansible, never supplied by CI.
        shutil.copyfile(self.templates / 'nginx-canary.conf', self.root / 'nginx-canary.conf')
        os.chmod(self.root / 'nginx-canary.conf', 0o644)
        env_path = self.root / f'.{mode}.env'
        previous_env = env_path.read_text() if env_path.exists() else None
        previous = self.state(f'{mode}-current')
        https, http = PORTS[mode]
        values = {'REGISTRY_IMAGE': request['registry_image'], 'IMAGE_TAG': request['tag'],
                  'DB_PASSWORD': password, 'HTTPS_PORT': str(https), 'HTTP_PORT': str(http),
                  'STABLE_NETWORK': f'{self.prefix}_default', 'BG_NETWORK': f'{self.prefix}-bluegreen'}
        atomic_write(env_path, ''.join(f"{key}='{value}'\n" for key, value in values.items()))
        try:
            with tempfile.TemporaryDirectory(prefix='devops-registry-') as auth:
                self.run(['docker', '--config', auth, 'login', request['registry'],
                          '-u', request['registry_user'], '--password-stdin'],
                         input=registry_password + '\n', text=True, stdout=subprocess.DEVNULL)
                self.compose(mode, 'config', '--quiet', auth=auth)
                self.compose(mode, 'pull', auth=auth)
                self.compose(mode, 'up', '-d', '--wait', '--wait-timeout', '180', auth=auth)
                self.wait_health(mode, request['tag'])
        except Exception:
            if previous_env is not None:
                atomic_write(env_path, previous_env)
                # Old images were already pulled; no expired CI registry token needed.
                with contextlib.suppress(Exception):
                    self.compose(mode, 'up', '-d', '--wait', '--wait-timeout', '180', '--pull', 'never')
            else:
                with contextlib.suppress(Exception):
                    self.compose(mode, 'down')
                env_path.unlink(missing_ok=True)
            raise
        if previous:
            self.save(f'{mode}-previous', previous)
        self.save(f'{mode}-current', {'tag': request['tag'], 'mode': mode})
        print(f'{mode}: deployed {request["tag"]}')

    def edge_config(self, color):
        return '''server {
    listen 8443 ssl;
    ssl_certificate /etc/nginx/ssl/server.crt;
    ssl_certificate_key /etc/nginx/ssl/server.key;
    resolver 127.0.0.11 valid=5s ipv6=off;
    location / {
        set $target https://nginx-COLOR:8443;
        proxy_pass $target;
        proxy_ssl_verify off;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
    }
}
'''.replace('COLOR', color)

    def switch(self, color, expected_tag=None):
        if color not in ('blue', 'green'):
            raise ValueError('Invalid color')
        release = self.state(f'{color}-current')
        if not release or expected_tag and release['tag'] != expected_tag:
            raise ValueError('Target release is missing or changed since testing')
        active = self.state('bg-active')
        if active and active['color'] == color:
            raise ValueError('This color is already active')
        self.wait_health(color, release['tag'])
        self.network()
        tls = self.root / 'edge/tls'
        tls.mkdir(parents=True, exist_ok=True)
        if not (tls / 'server.key').exists():
            self.run(['openssl', 'req', '-x509', '-nodes', '-newkey', 'rsa:2048', '-days', '365',
                      '-keyout', str(tls / 'server.key'), '-out', str(tls / 'server.crt'),
                      '-subj', '/CN=devops-stack.local'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.chmod(tls / 'server.key', 0o600)
        atomic_write(self.root / '.edge.env', f'BG_NETWORK={self.prefix}-bluegreen\n')
        path = self.root / 'edge/conf.d/default.conf'
        old_config = path.read_text() if path.exists() else None
        atomic_write(path, self.edge_config(color), 0o644)
        try:
            self.compose('edge', 'up', '-d')
            self.compose('edge', 'exec', '-T', 'nginx', 'nginx', '-t')
            self.compose('edge', 'exec', '-T', 'nginx', 'nginx', '-s', 'reload')
            self.wait_health('edge', release['tag'])
        except Exception:
            if old_config is not None:
                atomic_write(path, old_config, 0o644)
                with contextlib.suppress(Exception):
                    self.compose('edge', 'exec', '-T', 'nginx', 'nginx', '-s', 'reload')
            else:
                with contextlib.suppress(Exception):
                    self.compose('edge', 'down')
                path.unlink(missing_ok=True)
            raise
        if active:
            self.save('bg-previous', active)
        self.save('bg-active', {'color': color, 'tag': release['tag']})
        print(f'Blue/green gateway now routes to {color}:{release["tag"]}')

    def rollback(self):
        previous = self.state('bg-previous')
        if not previous:
            raise ValueError('No previous blue/green release')
        self.switch(previous['color'], previous['tag'])


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='action', required=True)
    apply = commands.add_parser('apply')
    apply.add_argument('bundle_id')
    apply.add_argument('mode', choices=(*MODES, 'promote-canary'))
    switch = commands.add_parser('switch')
    switch.add_argument('color', choices=('blue', 'green'))
    switch.add_argument('tag')
    commands.add_parser('rollback')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run through sudo')
    os.umask(0o077)
    config = json.loads(Path('/etc/devops-stack.json').read_text())
    controller = Controller(config)
    with open('/run/devops-stack.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == 'apply':
            if not re.fullmatch(r'\d+-\d+', args.bundle_id):
                parser.error('Invalid bundle ID')
            path = Path('/var/lib/devops-stack/incoming') / f'{args.bundle_id}.tar'
            try:
                request, password, token = read_bundle(path, pwd.getpwnam(config['deploy_user']).pw_uid)
                controller.apply(request, password, token, args.mode)
                mode = 'stable' if args.mode == 'promote-canary' else args.mode
                release = controller.state(f'{mode}-current')
            finally:
                path.unlink(missing_ok=True)
        elif args.action == 'switch':
            controller.switch(args.color, args.tag)
            release = controller.state('bg-active')
        else:
            controller.rollback()
            release = controller.state('bg-active')
        print('RELEASE_JSON=' + json.dumps(release))


if __name__ == '__main__':
    main()
