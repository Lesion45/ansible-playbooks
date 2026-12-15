import argparse
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('practice4_runner', Path(__file__).parents[1] / 'run.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class EvidenceTests(unittest.TestCase):
    def report(self, changed=0, failures=0, unreachable=0):
        return {'hosts': {'web-server-1': dict(changed=changed, failures=failures, unreachable=unreachable)}}

    def test_only_real_zero_change_counts_as_idempotent(self):
        self.assertEqual(runner.verify_recap(self.report(), unchanged=True), 0)
        with self.assertRaises(RuntimeError):
            runner.verify_recap(self.report(changed=1), unchanged=True)

    def test_failed_or_missing_evidence_cannot_be_pass(self):
        for value in ({}, {'hosts': {'web': {}}}, self.report(changed=-1),
                      self.report(failures=1), self.report(unreachable=1)):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                runner.verify_recap(value, unchanged=True)

    def test_fault_and_release_must_actually_change_state(self):
        with self.assertRaises(RuntimeError):
            runner.verify_recap(self.report(), changed=True)

    def test_version_context_changes_only_private_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'repo/frontend'
            source.mkdir(parents=True)
            (source / 'index.html').write_text('<h1>Original<br/>heading</h1>', encoding='utf-8')
            (source / '.env').write_text('must-not-copy-secret')
            work = root / 'private-workspace'
            work.mkdir()
            for tag in ('v1', 'v2'):
                target = work / ('frontend-' + tag)
                runner.frontend_context(source, target, tag, allowed_root=work)
                self.assertEqual((target / 'public/version.txt').read_text().strip(), tag)
                self.assertIn(tag, (target / 'index.html').read_text(encoding='utf-8'))
                self.assertFalse((target / '.env').exists())
            self.assertEqual((source / 'index.html').read_text(), '<h1>Original<br/>heading</h1>')

    def test_outside_build_path_is_rejected_before_deletion(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work, outside = root / 'work', root / 'outside'
            work.mkdir()
            outside.mkdir()
            marker = outside / 'keep.txt'
            marker.write_text('keep')
            with self.assertRaises(ValueError):
                runner.frontend_context(root / 'source', outside, 'v1', allowed_root=work)
            self.assertEqual(marker.read_text(), 'keep')

    def test_runtime_secrets_are_not_allowed_in_the_git_tree(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            args = argparse.Namespace(workspace=str(repo / 'runtime'))
            with self.assertRaises(ValueError):
                runner.Runner(repo, args)


class DiagnosticsTests(unittest.TestCase):
    def test_extracts_unique_tasks_and_handlers_without_result_payloads(self):
        log = '''TASK [Load Docker archive] ****************************************
changed: [web-server-1] => {"secret": "do-not-print"}
TASK [Read-only inspection] ***************************************
ok: [web-server-1]
TASK [Loop with changed items] ************************************
changed: [web-server-1] => (item=private-value)
changed: [web-server-1] => (item=another-private-value)
RUNNING HANDLER [Restart nginx] ***********************************
\x1b[0;33mchanged: [web-server-1]\x1b[0m
PLAY RECAP ********************************************************
web-server-1 : ok=4 changed=3 unreachable=0 failed=0
'''
        self.assertEqual(runner.changed_tasks_from_log(log), [
            {'task': 'Load Docker archive', 'host': 'web-server-1'},
            {'task': 'Loop with changed items', 'host': 'web-server-1'},
            {'task': 'Restart nginx', 'host': 'web-server-1'}])

    def test_read_only_cli_uses_latest_log_without_a_terminal_or_ssh(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reports = root / 'reports/run-1'
            reports.mkdir(parents=True)
            old, latest = reports / '01-old.txt', reports / '02-load.txt'
            old.write_text('TASK [Old task] ***\nchanged: [old-host]\n')
            latest.write_text('TASK [Load Docker archive] ***\nchanged: [web-server-1] => secret-payload\n')
            os.utime(old, ns=(1_000_000_000, 1_000_000_000))
            os.utime(latest, ns=(2_000_000_000, 2_000_000_000))
            before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
            result = subprocess.run([sys.executable, str(Path(runner.__file__)), '--diagnose-last',
                                     '--workspace', str(root)], capture_output=True, encoding='utf-8')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('CHANGED [web-server-1]: Load Docker archive', result.stdout)
            self.assertNotIn('secret-payload', result.stdout)
            self.assertNotIn('Old task', result.stdout)
            self.assertEqual(before, {path: path.read_bytes() for path in root.rglob('*') if path.is_file()})

    def test_failure_names_the_changed_task_and_still_rejects_nonzero(self):
        report = {'hosts': {'web': {'changed': 1, 'failures': 0, 'unreachable': 0}},
                  'changed_tasks': [{'host': 'web', 'task': 'Load Docker archive'}]}
        with self.assertRaisesRegex(RuntimeError, 'Load Docker archive'):
            runner.verify_recap(report, unchanged=True)


class EncodingTests(unittest.TestCase):
    def test_conflicting_locale_and_python_encoding_are_overridden(self):
        value = runner.utf8_environment({'LC_ALL': 'C', 'LANG': 'C',
                                         'PYTHONIOENCODING': 'cp1251', 'PYTHONUTF8': '0', 'KEEP': 'yes'})
        self.assertEqual(value['LC_ALL'], 'C.UTF-8')
        self.assertEqual(value['LANG'], 'C.UTF-8')
        self.assertEqual(value['PYTHONIOENCODING'], 'utf-8')
        self.assertEqual(value['PYTHONUTF8'], '1')
        self.assertEqual(value['KEEP'], 'yes')

    def test_capture_and_stream_ignore_non_utf8_system_default(self):
        text = 'Русский текст: проверка кодировки.\n'
        code = 'import sys; sys.stdout.buffer.write(' + repr(text.encode('utf-8')) + ')'
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / 'repo'
            repo.mkdir()
            args = argparse.Namespace(workspace=str(root / 'work'), host='192.0.2.10', user='devops')
            instance = runner.Runner(repo, args)
            logfile = root / 'output.txt'
            # Reproduce a CP1251 controller independently of the test host's locale.
            with patch.object(subprocess, '_text_encoding', return_value='cp1251'), contextlib.redirect_stdout(io.StringIO()):
                captured = instance.run([sys.executable, '-c', code], capture=True)
                streamed = instance.run([sys.executable, '-c', code], log=logfile)
            self.assertEqual(captured.stdout, text)
            self.assertEqual(streamed.stdout, text)
            self.assertEqual(logfile.read_bytes().decode('utf-8').replace('\r\n', '\n'), text)

    def test_check_command_works_with_ascii_stdio_without_touching_a_vm(self):
        env = dict(os.environ, LANG='C', LC_ALL='C', PYTHONUTF8='0',
                   PYTHONCOERCECLOCALE='0', PYTHONIOENCODING='ascii')
        result = subprocess.run([sys.executable, '-X', 'utf8=0', str(Path(runner.__file__)), '--check-encoding'],
                                env=env, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        value = result.stdout.decode('utf-8')
        self.assertIn('Привет!', value)
        self.assertIn('Дочерний процесс: проверка кириллицы.', value)


if __name__ == '__main__':
    unittest.main()
