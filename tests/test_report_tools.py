"""Consumer CLI, semantic comparisons, evidence and device setting tests."""
import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from reporting import core
from reporting.compare import compare_reports
from reporting.evidence import summarize_evidence, unity_order
from scripts import set_reporting
from tests.test_reporting import fixture, key

ROOT = pathlib.Path(__file__).resolve().parents[1]


class ToolTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.before = self.root / 'before.jsonl'
        self.after = self.root / 'after.jsonl'
        self.output = self.root / 'changes.jsonl'
        self.rows = fixture()
        self.write(self.before, self.rows)
        self.write(self.after, self.rows)

    @staticmethod
    def write(path, rows):
        path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')

    def compare(self):
        return compare_reports(self.before, self.after, self.output)

    def test_comparison_ignores_presentation_addresses_and_order(self):
        self.rows[3].update(csharp='new formatting', va='0x1234', rva='0x234')
        self.write(self.after, [self.rows[0], *reversed(self.rows[1:-1]), self.rows[-1]])
        summary = self.compare()
        self.assertEqual((summary['added'], summary['removed'], summary['changed']), (0, 0, 0))
        self.assertEqual(compare_reports(self.before, self.after, self.output, addresses=True)['changed'], 1)

    def test_changed_constant_and_flags(self):
        self.rows[3]['flags'] = 81
        self.rows[3]['value']['data'] = '0100000000000000'
        self.rows[3]['value']['literal'] = '1'
        self.write(self.after, self.rows)
        self.assertEqual(self.compare()['changed'], 1)
        changes = [json.loads(line) for line in self.output.read_text().splitlines()]
        self.assertEqual(changes[1]['before']['value']['data'], 'ffffffffffffffff')
        self.assertEqual(changes[1]['after']['value']['data'], '0100000000000000')

    def test_added_removed_and_exact_duplicates(self):
        self.rows[3]['name'] = 'New'
        self.rows[3]['key'] = key(self.rows[2]['key'], 'field', 'New')
        self.write(self.after, self.rows)
        summary = self.compare()
        self.assertEqual((summary['added'], summary['removed'], summary['changed']), (1, 1, 0))
        duplicate = copy.deepcopy(self.rows[3])
        duplicate['id'] = 'another'
        self.rows.insert(-1, duplicate)
        self.rows[-1]['counts']['fields'] = 2
        self.write(self.after, self.rows)
        self.assertEqual(self.compare()['added'], 2)

    def test_ambiguous_duplicates_are_not_guessed(self):
        for path, value in ((self.before, '01'), (self.after, '02')):
            rows = copy.deepcopy(self.rows)
            rows[3]['value']['data'] = value + '00000000000000'
            duplicate = copy.deepcopy(rows[3])
            duplicate['id'] = 'another'
            rows.insert(-1, duplicate)
            rows[-1]['counts']['fields'] = 2
            self.write(path, rows)
        summary = self.compare()
        self.assertEqual(summary['ambiguous_keys'], 1)
        self.assertEqual((summary['added'], summary['removed'], summary['changed']), (2, 2, 0))

    def test_bad_comparison_input_preserves_previous_result(self):
        self.compare()
        previous = self.output.read_bytes()
        self.after.write_text('invalid', encoding='utf-8')
        with self.assertRaises(core.ReportError):
            self.compare()
        self.assertEqual(self.output.read_bytes(), previous)

    def test_cli_inspect_export_query_and_precise_error(self):
        command = [sys.executable, '-O', '-W', 'error', '-m', 'reporting']
        inspect = subprocess.run(command + ['inspect', str(self.before)], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(inspect.returncode, 0, inspect.stderr)
        self.assertEqual(json.loads(inspect.stdout)['counts']['classes'], 1)
        query = subprocess.run(command + ['query', str(self.before), '--member', 'field', '--limit', '1'], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(query.returncode, 0, query.stderr)
        self.assertEqual(len(query.stdout.splitlines()), 2)
        failure = subprocess.run(command + ['query', str(self.before), '--limit', '-1'], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(failure.returncode, 1)
        self.assertEqual(json.loads(failure.stderr)['stage'], 'option')
        self.assertNotIn('Traceback', failure.stderr)

    def test_version_candidates_are_independent_and_numerically_sorted(self):
        records = [dict(kind='unity-editor-version', value=value, origin='owner project', confidence='declared')
                   for value in ('6000.3.10f1', '6000.3.9f1')]
        records.append(dict(kind='metadata-version', value='39', origin='header', confidence='observed'))
        result = summarize_evidence(records)['fields']
        self.assertEqual(result['unity-editor-version']['state'], 'conflicting')
        self.assertEqual(result['unity-editor-version']['candidates'][0]['value'], '6000.3.9f1')
        self.assertEqual(result['metadata-version']['state'], 'available')
        self.assertEqual(result['runtime-layout']['state'], 'absent')
        self.assertLess(unity_order('2022.3.1b10'), unity_order('2022.3.1f1'))
        with self.assertRaises(core.ReportError):
            summarize_evidence([dict(kind='unity-editor-version', value='metadata 39', origin='header', confidence='observed')])


class ReportingSettingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.module = self.root / 'module'
        self.module.mkdir()
        self.flag = self.module / 'structured'
        (self.module / 'targets.txt').write_text('original', encoding='utf-8')

    def run_setting(self, mode, stub=''):
        shell = 'ls() { echo u:object_r:fixture:s0; }\nchcon() { return 0; }\n' + stub + '\n'
        with patch.object(set_reporting, 'MODULE', 'module'):
            shell += set_reporting.update_script(mode, 'test')
        result = subprocess.run(['sh', '-c', shell], cwd=self.root, capture_output=True, text=True)
        self.assertEqual((self.module / 'targets.txt').read_text(), 'original')
        self.assertFalse((self.module / '.structured-test').exists())
        return result

    def test_idempotent_enable_disable(self):
        for mode in ('structured', 'structured', 'legacy', 'legacy'):
            result = self.run_setting(mode)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('reporting=' + mode, result.stdout)
            self.assertEqual(self.flag.exists(), mode == 'structured')
            if self.flag.exists():
                self.assertEqual(self.flag.read_bytes(), b'')

    def test_failed_publish_and_signal_keep_original(self):
        self.flag.write_bytes(b'original')
        for action in ('return 43', 'kill -TERM $$'):
            result = self.run_setting('structured', 'mv() { ' + action + '; }')
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.flag.read_bytes(), b'original')
            self.assertNotIn('reporting=structured', result.stdout)

    def test_link_and_directory_rejected(self):
        self.flag.symlink_to(self.module / 'targets.txt')
        self.assertNotEqual(self.run_setting('structured').returncode, 0)
        self.flag.unlink()
        self.flag.mkdir()
        self.assertNotEqual(self.run_setting('legacy').returncode, 0)
        self.assertTrue(self.flag.is_dir())


if __name__ == '__main__':
    unittest.main()
