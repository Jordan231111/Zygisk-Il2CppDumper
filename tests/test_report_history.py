"""History numbering, ownership, interruption and retention acceptance tests."""
import concurrent.futures
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

from reporting import core
from reporting.history import add_history, cleanup_history, entries, prune_history, read_json, STATE
from tests.test_reporting import fixture


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.source = self.root / 'source.jsonl'
        self.source.write_text(''.join(json.dumps(row) + '\n' for row in fixture()), encoding='utf-8')
        self.history = self.root / 'history'

    def test_numbered_history_and_explicit_retention(self):
        for number in range(1, 4):
            result = add_history(self.source, self.history)
            self.assertEqual(result['name'], f'report-{number:08d}')
        (self.history / 'unrelated.txt').write_bytes(b'preserve')
        preview = prune_history(self.history, 1, dry_run=True)
        self.assertEqual(preview['planned'], ['report-00000001', 'report-00000002'])
        self.assertEqual(preview['removed'], [])
        self.assertEqual(len(entries(self.history)), 3)
        result = prune_history(self.history, 1)
        self.assertEqual(result['retained'], 1)
        self.assertEqual((self.history / 'unrelated.txt').read_bytes(), b'preserve')
        self.assertEqual(add_history(self.source, self.history)['sequence'], 4)

    def test_concurrent_writers_never_reuse_a_sequence(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda unused: add_history(self.source, self.history), range(8)))
        self.assertEqual(sorted(r['sequence'] for r in results), list(range(1, 9)))
        self.assertEqual(len(entries(self.history, verify=True)), 8)

    def test_failure_after_reservation_leaves_a_gap_and_no_generation(self):
        original = core.inspect_report
        calls = 0
        def fail_copy(source):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise core.ReportError('fixture', 'interrupted validation')
            return original(source)
        with patch('reporting.history.core.inspect_report', side_effect=fail_copy):
            with self.assertRaises(core.ReportError):
                add_history(self.source, self.history)
        self.assertEqual(entries(self.history), [])
        self.assertEqual(list(self.history.glob('.pending-history-*')), [])
        self.assertEqual(read_json(self.history / STATE)['last_sequence'], 1)
        self.assertEqual(add_history(self.source, self.history)['sequence'], 2)

    def test_changed_or_extra_files_are_preserved(self):
        add_history(self.source, self.history)
        directory = self.history / 'report-00000001'
        (directory / 'owner-note.txt').write_bytes(b'keep')
        with self.assertRaises(core.ReportError) as failure:
            prune_history(self.history, 0)
        self.assertEqual(failure.exception.stage, 'history')
        self.assertTrue((directory / 'declarations.jsonl').is_file())
        (directory / 'owner-note.txt').unlink()
        (directory / 'declarations.jsonl').write_bytes(b'changed')
        with self.assertRaises(core.ReportError) as failure:
            prune_history(self.history, 0)
        self.assertEqual(failure.exception.stage, 'integrity')
        self.assertEqual((directory / 'declarations.jsonl').read_bytes(), b'changed')

    def test_unrecognized_directory_and_link_are_not_pruned(self):
        self.history.mkdir()
        (self.history / 'report-00000001').mkdir()
        (self.history / 'report-00000001/user.txt').write_bytes(b'keep')
        result = add_history(self.source, self.history)
        self.assertEqual(result['sequence'], 2)
        prune_history(self.history, 0)
        self.assertEqual((self.history / 'report-00000001/user.txt').read_bytes(), b'keep')
        alias = self.root / 'alias'
        alias.symlink_to(self.history, target_is_directory=True)
        with self.assertRaises(core.ReportError):
            add_history(self.source, alias)

    def test_unknown_state_file_is_not_overwritten(self):
        self.history.mkdir()
        path = self.history / STATE
        path.write_text('{"owner":"unrelated"}', encoding='utf-8')
        with self.assertRaises(core.ReportError):
            add_history(self.source, self.history)
        self.assertEqual(path.read_text(), '{"owner":"unrelated"}')

    def test_cleanup_failure_retires_the_generation_and_can_be_retried(self):
        add_history(self.source, self.history)
        original = pathlib.Path.unlink
        def fail_payload(path, *args, **kwargs):
            if path.name == 'declarations.jsonl' and path.parent.name.startswith('.retired-'):
                raise PermissionError('synthetic cleanup failure')
            return original(path, *args, **kwargs)
        with patch.object(pathlib.Path, 'unlink', fail_payload):
            result = prune_history(self.history, 0)
        self.assertEqual(entries(self.history), [])
        self.assertEqual(result['removed'], ['report-00000001'])
        self.assertEqual(len(result['cleanup_failures']), 1)
        self.assertEqual(len(list(self.history.glob('.retired-*'))), 1)
        retry = cleanup_history(self.history)
        self.assertEqual(len(retry['cleaned']), 1)
        self.assertEqual(retry['cleanup_failures'], [])


if __name__ == '__main__':
    unittest.main()
