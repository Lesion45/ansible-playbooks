import argparse
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('practice2_demo', Path(__file__).parents[1] / 'practice2_demo.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DemoSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        args = argparse.Namespace(auto=True, skip_build=True, basic=False, compare_images=False, host='192.0.2.10')
        self.demo = module.Demo(self.root, args)
        self.demo.say = Mock()

    def test_password_is_reused_and_regular_env_is_untouched(self):
        normal = self.root / '.env'
        normal.write_text('existing-secret-must-stay\n')
        self.demo.setup_env()
        original = self.demo.env_file.read_bytes()
        self.demo.setup_env()
        self.assertEqual(self.demo.env_file.read_bytes(), original)
        self.assertEqual(normal.read_text(), 'existing-secret-must-stay\n')
        self.assertEqual(self.demo.environment['HTTPS_PORT'], '18443')
        if os.name == 'posix':
            self.assertEqual(self.demo.env_file.stat().st_mode & 0o777, 0o600)

    def test_unmanaged_env_is_rejected_without_overwrite(self):
        self.demo.env_file.write_text('DB_PASSWORD=existing\n')
        with self.assertRaises(ValueError):
            self.demo.setup_env()
        self.assertEqual(self.demo.env_file.read_text(), 'DB_PASSWORD=existing\n')

    def test_inherited_compose_settings_cannot_select_another_project(self):
        with patch.dict(os.environ, {'COMPOSE_PROJECT_NAME': 'production', 'DB_PASSWORD': 'foreign'}):
            demo = module.Demo(self.root, self.demo.args)
        demo.setup_env()
        self.assertNotEqual(demo.environment['DB_PASSWORD'], 'foreign')
        demo.run = Mock(return_value=subprocess.CompletedProcess([], 0, ''))
        demo.compose('down')
        command = demo.run.call_args.args[0]
        self.assertEqual(command[command.index('-p') + 1], 'practice2-screens')
        self.assertIn('--env-file', command)
        self.assertNotIn('--volumes', command)
        self.assertNotIn('-v', command)

    def test_failure_during_diagnostic_still_restores_normal_compose(self):
        self.demo.compose = Mock()
        self.demo.ready = Mock()
        with self.assertRaisesRegex(RuntimeError, 'intentional'):
            with self.demo.restore(recreate=True):
                raise RuntimeError('intentional')
        self.demo.compose.assert_called_once_with('up', '-d', '--wait', '--wait-timeout', '180',
                                                 '--force-recreate', 'db', 'backend')
        self.demo.ready.assert_called_once_with()

    def test_interrupt_during_diagnostic_also_restores(self):
        self.demo.compose = Mock()
        self.demo.ready = Mock()
        with self.assertRaises(KeyboardInterrupt):
            with self.demo.restore():
                raise KeyboardInterrupt()
        self.demo.compose.assert_called_once_with('up', '-d', '--wait', '--wait-timeout', '180')
        self.demo.ready.assert_called_once_with()

    def test_failing_stage_never_prints_pass(self):
        self.demo.say = Mock()
        with self.assertRaises(RuntimeError):
            self.demo.section(1, 'failing stage', Mock(side_effect=RuntimeError('actual failure')))
        self.assertFalse(any(str(call.args[0]).startswith('\nPASS:') for call in self.demo.say.call_args_list))

    def test_password_does_not_appear_in_compose_command_log(self):
        self.demo.setup_env()
        result = subprocess.CompletedProcess([], 0, '')
        with patch.object(module.subprocess, 'run', return_value=result), contextlib.redirect_stdout(io.StringIO()):
            self.demo.compose('config', '--quiet')
        commands = '\n'.join(str(call.args[0]) for call in self.demo.say.call_args_list)
        self.assertNotIn(self.demo.environment['DB_PASSWORD'], commands)


if __name__ == '__main__':
    unittest.main()
