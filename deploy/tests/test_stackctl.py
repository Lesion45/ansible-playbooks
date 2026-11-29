import importlib.util
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('stackctl', Path(__file__).parents[1] / 'stackctl.py')
ctl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ctl)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = {'root': str(self.root), 'templates': str(self.root / 'templates'),
                       'registry': '192.168.0.202:5000',
                       'registry_image': '192.168.0.202:5000/devops-stack/devops-stack'}
        self.request = {**{k: self.config[k] for k in ('registry', 'registry_image')},
                        'tag': 'abc12345', 'registry_user': 'gitlab-ci-token'}
        self.controller = ctl.Controller(self.config)
        self.controller.network = Mock()
        self.controller.run = Mock()
        self.controller.compose = Mock()
        self.controller.wait_health = Mock()
        templates = self.root / 'templates'
        templates.mkdir()
        (templates / 'nginx-canary.conf').write_text('fixed proxy config')

    def archive(self, extra=None):
        path = self.root / 'request.tar'
        with tarfile.open(path, 'w') as output:
            values = {'request.json': json.dumps(self.request), 'db_password': 'a' * 24,
                      'registry_password': 'test-token'}
            for name, value in values.items():
                item = tarfile.TarInfo(name)
                item.size = len(value.encode())
                output.addfile(item, io.BytesIO(value.encode()))
            if extra:
                output.addfile(extra)
        return path

    def test_valid_bundle(self):
        request, password, token = ctl.read_bundle(self.archive(), os.getuid())
        self.assertEqual(request, self.request)
        self.assertEqual(password, 'a' * 24)
        self.assertEqual(token, 'test-token')

    def test_rejects_archive_traversal_and_symlink_and_duplicate(self):
        for name, kind in [('../escape', tarfile.REGTYPE), ('request.json', tarfile.SYMTYPE),
                           ('request.json', tarfile.REGTYPE), ('compose.yml', tarfile.REGTYPE)]:
            with self.subTest(name=name, kind=kind):
                item = tarfile.TarInfo(name)
                item.type = kind
                item.linkname = '/etc/passwd'
                with self.assertRaises(ValueError):
                    ctl.read_bundle(self.archive(item), os.getuid())

    def test_rejects_symlink_bundle(self):
        original = self.archive()
        link = self.root / 'link.tar'
        link.symlink_to(original)
        with self.assertRaises(OSError):
            ctl.read_bundle(link, os.getuid())

    def test_rejects_foreign_registry_and_shell_tag(self):
        for update in ({'registry_image': 'attacker/repo'}, {'tag': 'abc;id'}, {'tag': '-bad'}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                ctl.validate_request({**self.request, **update}, self.config)

    def test_password_change_does_not_overwrite_database_secret(self):
        self.controller.password('first-secret-123456')
        with self.assertRaises(ValueError):
            self.controller.password('other-secret-123456')
        self.assertEqual((self.root / '.db-password').read_text(), 'first-secret-123456')
        self.assertEqual((self.root / '.db-password').stat().st_mode & 0o777, 0o600)

    def test_active_color_cannot_be_replaced(self):
        self.controller.save('bg-active', {'color': 'blue', 'tag': 'old'})
        with self.assertRaisesRegex(ValueError, 'inactive'):
            self.controller.apply(self.request, 'a' * 24, 'token', 'blue')
        self.controller.compose.assert_not_called()

    def test_failed_deployment_restores_previous_env_and_state(self):
        ctl.atomic_write(self.root / '.stable.env', 'IMAGE_TAG=old\n')
        self.controller.save('stable-current', {'tag': 'old', 'mode': 'stable'})
        self.controller.wait_health.side_effect = RuntimeError('unhealthy')
        with self.assertRaises(RuntimeError):
            self.controller.apply(self.request, 'a' * 24, 'token', 'stable')
        self.assertEqual((self.root / '.stable.env').read_text(), 'IMAGE_TAG=old\n')
        self.assertEqual(self.controller.state('stable-current')['tag'], 'old')
        self.assertIn('--pull', self.controller.compose.call_args.args)

    def test_canary_promotion_rejects_another_pipeline_candidate(self):
        self.controller.save('canary-current', {'tag': 'newer-candidate'})
        with self.assertRaisesRegex(ValueError, 'Canary tag changed'):
            self.controller.apply(self.request, 'a' * 24, 'token', 'promote-canary')

    def test_failed_switch_restores_route_and_does_not_change_active_state(self):
        self.controller.save('blue-current', {'tag': 'old'})
        self.controller.save('green-current', {'tag': 'new'})
        self.controller.save('bg-active', {'color': 'blue', 'tag': 'old'})
        path = self.root / 'edge/conf.d/default.conf'
        ctl.atomic_write(path, 'route to blue', 0o644)
        tls = self.root / 'edge/tls'
        tls.mkdir()
        (tls / 'server.key').touch()
        self.controller.wait_health.side_effect = [None, RuntimeError('edge unhealthy')]
        with self.assertRaises(RuntimeError):
            self.controller.switch('green', 'new')
        self.assertEqual(path.read_text(), 'route to blue')
        self.assertEqual(self.controller.state('bg-active'), {'color': 'blue', 'tag': 'old'})
        self.assertIsNone(self.controller.state('bg-previous'))

    def test_switch_rejects_target_changed_after_check(self):
        self.controller.save('green-current', {'tag': 'other'})
        with self.assertRaises(ValueError):
            self.controller.switch('green', 'tested')
        self.controller.compose.assert_not_called()

    def test_rollback_uses_previous_color_without_rebuild(self):
        self.controller.save('bg-previous', {'color': 'blue', 'tag': 'release-1'})
        self.controller.switch = Mock()
        self.controller.rollback()
        self.controller.switch.assert_called_once_with('blue', 'release-1')


if __name__ == '__main__':
    unittest.main()
