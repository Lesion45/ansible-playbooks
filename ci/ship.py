#!/usr/bin/env python3
"""Transfer a release request over verified SSH; secrets never become artifacts."""
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile


def required(name):
    value = os.environ.get(name, '')
    if not value:
        raise ValueError(f'Set GitLab variable {name}')
    return value


def main():
    action = sys.argv[1]
    if action not in ('stable', 'canary', 'promote-canary', 'color', 'switch', 'rollback'):
        raise ValueError('Unknown action')
    host = required('DEPLOY_HOST')
    user = os.environ.get('DEPLOY_USER', 'admin')
    port = os.environ.get('DEPLOY_SSH_PORT', '22')
    if not re.fullmatch(r'[A-Za-z0-9.-]+', host) or not re.fullmatch(r'[a-z_][a-z0-9_-]*', user):
        raise ValueError('Invalid SSH host or user')
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError('Invalid SSH port')
    color = os.environ.get('DEPLOYED_COLOR') or os.environ.get('DEPLOY_COLOR', 'blue')
    if color not in ('blue', 'green'):
        raise ValueError('DEPLOY_COLOR must be blue or green')
    tag = (os.environ.get('DEPLOYED_TAG') or os.environ.get('IMAGE_TAG')
           or os.environ.get('CI_COMMIT_TAG') or required('CI_COMMIT_SHORT_SHA'))
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', tag):
        raise ValueError('Invalid image tag')
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        for variable, filename in [('SSH_PRIVATE_KEY', 'key'), ('SSH_KNOWN_HOSTS', 'known_hosts')]:
            value = required(variable)
            source = Path(value)
            if len(value) > 1024 or '\n' in value or '\r' in value or not source.is_absolute():
                raise ValueError(f'{variable} must be a GitLab File variable')
            try:
                exists = source.is_file()
            except OSError:
                exists = False
            if not exists:
                raise ValueError(f'{variable} must be a GitLab File variable')
            destination = tmp / filename
            destination.write_bytes(source.read_bytes().replace(b'\r\n', b'\n').rstrip(b'\n') + b'\n')
            destination.chmod(0o600)
        common = ['-i', str(tmp / 'key'), '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes',
                  '-o', 'StrictHostKeyChecking=yes', '-o', f'UserKnownHostsFile={tmp / "known_hosts"}',
                  '-o', 'ConnectTimeout=15']
        target = f'{user}@{host}'
        command = ['sudo', '-n', '/usr/local/sbin/devops-stack-ctl']
        if action in ('switch', 'rollback'):
            command += [action] + ([color, tag] if action == 'switch' else [])
        else:
            mode = color if action == 'color' else action
            bundle_id = f'{required("CI_PIPELINE_ID")}-{required("CI_JOB_ID")}'
            if not re.fullmatch(r'\d+-\d+', bundle_id):
                raise ValueError('Invalid pipeline/job ID')
            request = {'registry': required('CI_REGISTRY'), 'registry_image': required('CI_REGISTRY_IMAGE'),
                       'registry_user': required('CI_REGISTRY_USER'), 'tag': tag}
            members = {'request.json': json.dumps(request), 'db_password': required('DB_PASSWORD'),
                       'registry_password': required('CI_REGISTRY_PASSWORD')}
            bundle = tmp / 'request.tar'
            with tarfile.open(bundle, 'w') as archive:
                for name, value in members.items():
                    data = value.encode()
                    member = tarfile.TarInfo(name)
                    member.size, member.mode = len(data), 0o600
                    archive.addfile(member, io.BytesIO(data))
            subprocess.run(['scp', *common, '-P', port, str(bundle),
                            f'{target}:/var/lib/devops-stack/incoming/{bundle_id}.tar'], check=True)
            command += ['apply', bundle_id, mode]
        result = subprocess.run(['ssh', *common, '-p', port, target, shlex.join(command)],
                                capture_output=True, text=True)
        print(result.stdout, end='')
        print(result.stderr, end='', file=sys.stderr)
        result.check_returncode()
        records = [line.removeprefix('RELEASE_JSON=') for line in result.stdout.splitlines()
                   if line.startswith('RELEASE_JSON=')]
        if not records:
            raise RuntimeError('Deployment controller did not return release metadata')
        release = json.loads(records[-1])
        tag = release['tag']
        color = release.get('color', color)
    output = Path('.ci-out')
    output.mkdir(exist_ok=True)
    (output / 'deployment.json').write_text(json.dumps({'action': action, 'host': host, 'tag': tag,
                                                       'color': color}, indent=2) + '\n')
    (output / 'release.env').write_text(f'DEPLOYED_TAG={tag}\nDEPLOYED_COLOR={color}\n')


if __name__ == '__main__':
    main()
