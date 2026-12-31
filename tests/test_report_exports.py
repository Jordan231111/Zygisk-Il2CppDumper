"""Independent semantic, selection and deterministic export acceptance tests."""
import copy
import csv
import json
import pathlib
import random
import tempfile
import unittest

from reporting import core
from reporting.export import export_report
from reporting.query import Report, Selection
from tests.test_reporting import fixture, key


class ExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.source = self.root / 'source.jsonl'
        self.rows = fixture()
        self.rows[2]['category'] = 'class'
        self.rows[2]['csharp'] = '\n// Type ID: 0.0\npublic class Example'
        self.rows[3]['csharp'] = '\tpublic const System.UInt64 Value = 18446744073709551615;\n'
        self.write()

    def write(self, path=None, rows=None):
        (path or self.source).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n'
                                                for r in (rows or self.rows)), encoding='utf-8')

    def exported(self, destination='export', **options):
        output = self.root / destination
        summary = export_report(self.source, output, **options)
        return output, summary

    def test_owner_context_and_exact_excluded_counts(self):
        with Report(self.source) as report:
            selected = report.select(Selection(member='field', visibility='public'))
            self.assertEqual(selected['selected'], 3)
            self.assertEqual(selected['context'], 2)
            self.assertEqual(selected['excluded'], 0)
            self.assertEqual(selected['scope'], 'filtered')
            self.assertEqual([r['kind'] for r in report.records(kind='field')], ['field'])
            self.assertEqual(list(report.groups()), [('Fixture.dll', 'Example', 'class', 1)])

    def test_all_filters_and_literal_search(self):
        with Report(self.source) as report:
            for selection in (Selection(assembly='Fixture.dll'), Selection(namespace='Example'),
                              Selection(category='class'), Selection(search='界面')):
                self.assertGreater(report.select(selection)['selected'], 0)
            for selection in (Selection(assembly='absent'), Selection(namespace='absent'),
                              Selection(category='interface'), Selection(visibility='private'),
                              Selection(search="' OR 1=1 --"), Selection(warnings=True)):
                self.assertEqual(report.select(selection)['selected'], 0)

    def test_jsonl_roundtrip_and_maximum_integer(self):
        directory, summary = self.exported()
        result = core.inspect_report(directory / 'declarations.jsonl')
        self.assertEqual(result['counts'], summary['counts'])
        self.assertEqual(result['records'], dict(assembly=1, type=1, field=1))
        self.assertIn('18446744073709551615', (directory / 'declarations.jsonl').read_text())

    def test_empty_selection_is_explicit_valid_report(self):
        directory, summary = self.exported(selection=Selection(assembly='absent'))
        result = core.inspect_report(directory / 'declarations.jsonl')
        self.assertEqual(result['records'], {})
        self.assertEqual(summary['selection']['excluded'], 3)
        self.assertEqual(result['header']['selection']['scope'], 'filtered')

    def test_determinism_with_duplicate_parents_and_changed_run_ids(self):
        duplicate_type = copy.deepcopy(self.rows[2])
        duplicate_type['id'] = 't99'
        duplicate_type['csharp'] = duplicate_type['csharp'].replace('0.0', '0.99')
        duplicate_field = copy.deepcopy(self.rows[3])
        duplicate_field['id'] = 't99.field.0'
        duplicate_field['owner'] = 't99'
        duplicate_field['name'] = 'Other'
        duplicate_field['key'] = key(duplicate_type['key'], 'field', 'Other')
        self.rows[-1]['counts'].update(classes=2, fields=2)
        self.rows[-1:-1] = [duplicate_type, duplicate_field]
        self.write()
        first, unused = self.exported('first', profile='diff')
        shuffled = copy.deepcopy(self.rows[1:-1])
        random.Random(41).shuffle(shuffled)
        mapping = {r['id']: f'changed.{i}' for i, r in enumerate(shuffled)}
        for row in shuffled:
            row['id'] = mapping[row['id']]
            row['owner'] = mapping.get(row['owner'], '')
            row['csharp'] = 'formatting changed only\r\n'
            row['va'] = '0xdeadbeef'
        self.write(rows=[self.rows[0], *shuffled, self.rows[-1]])
        second, unused = self.exported('second', profile='diff')
        self.assertEqual((first / 'declarations.jsonl').read_bytes(), (second / 'declarations.jsonl').read_bytes())
        self.assertEqual(core.inspect_report(second / 'declarations.jsonl')['duplicate_keys'], 1)

    def test_exact_duplicate_members_are_preserved(self):
        duplicate = copy.deepcopy(self.rows[3])
        duplicate['id'] = 'second-field'
        self.rows.insert(-1, duplicate)
        self.rows[-1]['counts']['fields'] += 1
        self.write()
        output, unused = self.exported(profile='diff')
        self.assertEqual(core.inspect_report(output / 'declarations.jsonl')['records']['field'], 2)

    def test_redaction_removes_optional_values_and_addresses(self):
        self.rows[3]['va'] = '0xdeadbeef'
        self.rows[3]['csharp'] = 'PRIVATE VALUE 18446744073709551615'
        self.write()
        output, summary = self.exported(profile='redacted')
        content = (output / 'declarations.jsonl').read_text()
        for private in ('deadbeef', 'PRIVATE VALUE', '18446744073709551615', 'ffffffffffffffff'):
            self.assertNotIn(private, content)
        self.assertIn('redacted', content)
        self.assertNotIn('source_sha256', summary)
        core.inspect_report(output / 'declarations.jsonl')

    def test_redacted_identities_do_not_depend_on_removed_values(self):
        first, unused = self.exported('first-redacted', profile='redacted')
        self.rows[3]['value']['data'] = '0100000000000000'
        self.rows[3]['value']['literal'] = '1'
        self.rows[3]['unknown_extension'] = 'PRIVATE EXTENSION'
        self.write()
        second, unused = self.exported('second-redacted', profile='redacted')
        self.assertEqual((first / 'declarations.jsonl').read_bytes(), (second / 'declarations.jsonl').read_bytes())
        self.assertNotIn('PRIVATE EXTENSION', (second / 'declarations.jsonl').read_text())

    def test_filter_scope_survives_an_unfiltered_followup_export(self):
        first, unused = self.exported('selected', selection=Selection(member='field'))
        output = self.root / 'derived'
        summary = export_report(first / 'declarations.jsonl', output)
        result = core.inspect_report(output / 'declarations.jsonl')
        self.assertEqual(summary['selection']['scope'], 'filtered')
        self.assertEqual(result['header']['selection']['scope'], 'filtered')
        self.assertEqual(result['header']['selection_history'][0]['criteria'], {'member': 'field'})

    def test_redaction_removes_filter_values(self):
        output, summary = self.exported(profile='redacted', selection=Selection(search='PRIVATE QUERY'))
        self.assertNotIn('PRIVATE QUERY', (output / 'declarations.jsonl').read_text())
        self.assertNotIn('PRIVATE QUERY', json.dumps(summary))

    def test_csharp_parallel_outputs_and_paths_are_identical(self):
        first, unused = self.exported('one', format='csharp', split='type', workers=1)
        second, unused = self.exported('many', format='csharp', split='type', workers=4)
        paths = [p.relative_to(first) for p in first.rglob('*') if p.is_file()]
        self.assertEqual(sorted(str(p) for p in paths), sorted(str(p.relative_to(second)) for p in second.rglob('*') if p.is_file()))
        for path in paths:
            self.assertEqual((first / path).read_bytes(), (second / path).read_bytes(), str(path))
        mapping = [json.loads(line) for line in (first / 'paths.jsonl').read_text().splitlines()]
        self.assertEqual(len(mapping), 1)
        self.assertLess(len(mapping[0]['path']), 160)
        self.assertTrue(mapping[0]['path'].isascii())
        text = (first / mapping[0]['path']).read_text()
        self.assertIn('18446744073709551615', text)
        self.assertNotIn('Type ID:', text)
        self.assertEqual(text.count('{'), 1)
        self.assertEqual(text.count('}'), 1)

    def test_grouped_type_counts_and_path_map(self):
        for split in (None, 'assembly', 'namespace'):
            with self.subTest(split=split):
                output, summary = self.exported(str(split), format='csharp', split=split)
                mapping = [json.loads(line) for line in (output / 'paths.jsonl').read_text().splitlines()]
                self.assertEqual(len(mapping), summary['counts']['classes'])
                self.assertEqual(len(list(output.glob('*.cs'))), 1)

    def test_csv_and_tsv_quoting_unicode(self):
        self.rows[3]['name'] = '界面,"value"\tmore'
        self.rows[3]['key'] = key(self.rows[2]['key'], 'field', self.rows[3]['name'])
        self.write()
        for fmt, delimiter in (('csv', ','), ('tsv', '\t')):
            output, unused = self.exported(fmt, format=fmt)
            with (output / ('summary.' + fmt)).open(newline='') as file:
                rows = list(csv.DictReader(file, delimiter=delimiter))
            self.assertEqual(next(r for r in rows if r['kind'] == 'field')['name'], self.rows[3]['name'])

    def test_html_escapes_active_content(self):
        self.rows[3]['csharp'] = '<script>alert("fixture")</script>'
        self.write()
        output, unused = self.exported(format='html')
        text = (output / 'index.html').read_text()
        self.assertNotIn('<script>', text)
        self.assertIn('&lt;script&gt;', text)

    def test_existing_output_and_failed_export_are_preserved(self):
        output, unused = self.exported()
        previous = (output / 'declarations.jsonl').read_bytes()
        with self.assertRaises(core.ReportError) as error:
            export_report(self.source, output)
        self.assertEqual(error.exception.stage, 'output')
        self.assertEqual((output / 'declarations.jsonl').read_bytes(), previous)
        with self.assertRaises(core.ReportError):
            self.exported('failed', format='csharp', profile='legacy')
        self.assertFalse((self.root / 'failed').exists())
        self.assertEqual(list(self.root.glob('.report-export-*')), [])

    def test_byte_budget_is_enforced_before_publication_with_parallel_workers(self):
        for fmt, split in (('jsonl', None), ('csharp', 'type'), ('html', None)):
            with self.subTest(format=fmt):
                with self.assertRaises(core.ReportError) as error:
                    self.exported(fmt, format=fmt, split=split, workers=4, byte_limit=10)
                self.assertEqual(error.exception.stage, 'limit')
                self.assertFalse((self.root / fmt).exists())
                self.assertEqual(list(self.root.glob('.report-export-*')), [])


if __name__ == '__main__':
    unittest.main()
