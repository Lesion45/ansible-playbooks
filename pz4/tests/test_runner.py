import argparse
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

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


if __name__ == '__main__':
    unittest.main()
