import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('ship', Path(__file__).parents[2] / 'ci/ship.py')
ship = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ship)


class ShipmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'key').write_text('dummy-key-for-test-only\n')
        (self.root / 'hosts').write_text('dummy-host-key-for-test-only\n')
        self.env = {'DEPLOY_HOST': '192.0.2.10', 'DEPLOY_USER': 'admin',
                    'SSH_PRIVATE_KEY': str(self.root / 'key'), 'SSH_KNOWN_HOSTS': str(self.root / 'hosts'),
                    'CI_COMMIT_SHORT_SHA': 'newsha', 'CI_PIPELINE_ID': '12', 'CI_JOB_ID': '34',
                    'CI_REGISTRY': 'registry.example:5000', 'CI_REGISTRY_IMAGE': 'registry.example:5000/group/project',
                    'CI_REGISTRY_USER': 'gitlab-ci-token', 'CI_REGISTRY_PASSWORD': 'test-token-only',
                    'DB_PASSWORD': 'test-password-only'}

    def invoke(self, action, remote_release):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == 'scp':
                with tarfile.open(command[-2]) as bundle:
                    self.assertEqual(set(bundle.getnames()), {'request.json', 'db_password', 'registry_password'})
                    request = json.load(bundle.extractfile('request.json'))
                    self.assertEqual(request['tag'], self.env.get('DEPLOYED_TAG', self.env.get('IMAGE_TAG', 'newsha')))
            return subprocess.CompletedProcess(command, 0, 'RELEASE_JSON=' + json.dumps(remote_release) + '\n', '')

        with (patch.dict(os.environ, self.env, clear=True), patch.object(sys, 'argv', ['ship.py', action]),
              patch.object(ship.subprocess, 'run', side_effect=run), contextlib.chdir(self.root),
              contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
            ship.main()
        return calls

    def test_manual_old_tag_reaches_bundle_and_smoke_metadata_without_secrets(self):
        self.env['IMAGE_TAG'] = 'oldsha'
        calls = self.invoke('stable', {'tag': 'oldsha', 'mode': 'stable'})
        self.assertEqual([cmd[0] for cmd in calls], ['scp', 'ssh'])
        self.assertIn('StrictHostKeyChecking=yes', calls[-1])
        self.assertIn('sudo -n /usr/local/sbin/devops-stack-ctl apply 12-34 stable', calls[-1])
        self.assertIn('DEPLOYED_TAG=oldsha', (self.root / '.ci-out/release.env').read_text())
        artifacts = ''.join(path.read_text() for path in (self.root / '.ci-out').iterdir())
        self.assertNotIn(self.env['DB_PASSWORD'], artifacts)
        self.assertNotIn(self.env['CI_REGISTRY_PASSWORD'], artifacts)

    def test_promotion_uses_tested_tag_even_if_pipeline_default_is_different(self):
        self.env.update({'IMAGE_TAG': 'pipeline-default', 'DEPLOYED_TAG': 'tested-candidate'})
        self.invoke('promote-canary', {'tag': 'tested-candidate', 'mode': 'stable'})

    def test_rollback_requires_no_registry_password_and_records_actual_restored_tag(self):
        for name in ('CI_REGISTRY', 'CI_REGISTRY_IMAGE', 'CI_REGISTRY_USER', 'CI_REGISTRY_PASSWORD', 'DB_PASSWORD'):
            self.env.pop(name)
        calls = self.invoke('rollback', {'tag': 'previous-release', 'color': 'green'})
        self.assertEqual([cmd[0] for cmd in calls], ['ssh'])
        self.assertIn('DEPLOYED_TAG=previous-release', (self.root / '.ci-out/release.env').read_text())

    def test_inline_private_key_is_rejected_without_echoing_its_value(self):
        self.env['SSH_PRIVATE_KEY'] = 'dummy-secret-line\n' * 100
        with self.assertRaises(ValueError) as error:
            self.invoke('stable', {'tag': 'unused'})
        self.assertNotIn('dummy-secret-line', str(error.exception))

    def test_ssh_option_injection_is_rejected(self):
        self.env['DEPLOY_HOST'] = '-oProxyCommand=malicious'
        with self.assertRaises(ValueError):
            self.invoke('stable', {'tag': 'unused'})


if __name__ == '__main__':
    unittest.main()
