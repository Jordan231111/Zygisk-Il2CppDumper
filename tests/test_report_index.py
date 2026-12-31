"""Prepared caches preserve sources and avoid repeating report import/sorting."""
import contextlib
import json
import pathlib
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from reporting import core
from reporting.export import export_report
from reporting.query import Report, Selection, create_index
from tests.test_reporting import fixture


class IndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.source = self.root / 'fixture.jsonl'
        self.source.write_text(''.join(json.dumps(row) + '\n' for row in fixture()), encoding='utf-8')
        self.index = self.root / 'saved.sqlite'
        create_index(self.source, self.index)
        self.original = self.index.read_bytes()

    def test_cache_reuses_normalization_without_reimport(self):
        with patch.object(core, 'import_report', side_effect=AssertionError('reimported')), \
                patch.object(Report, '_prepare', side_effect=AssertionError('renormalized')):
            with Report(self.index) as report:
                selected = report.select(Selection(member='field'))
                self.assertEqual(selected['context'], 2)
                self.assertEqual(report.summary['integrity'], 'cached')
                self.assertEqual(len(list(report.records())), 3)
        self.assertEqual(self.index.read_bytes(), self.original)

    def test_cached_and_original_exports_match(self):
        first, second = self.root / 'first', self.root / 'second'
        export_report(self.source, first, profile='diff')
        export_report(self.index, second, profile='diff')
        self.assertEqual((first / 'declarations.jsonl').read_bytes(), (second / 'declarations.jsonl').read_bytes())
        self.assertEqual(self.index.read_bytes(), self.original)

    def test_address_mode_rebuilds_only_the_private_copy(self):
        with Report(self.index, addresses=True) as report:
            report.select()
            self.assertEqual(len(list(report.records())), 3)
        self.assertEqual(self.index.read_bytes(), self.original)

    def test_failed_replacement_preserves_previous_cache(self):
        self.source.write_text('invalid\n', encoding='utf-8')
        with self.assertRaises(core.ReportError):
            create_index(self.source, self.index)
        self.assertEqual(self.index.read_bytes(), self.original)
        self.assertFalse(list(self.root.glob('.prepared-index-*')))

    def test_unversioned_database_is_rejected(self):
        with contextlib.closing(sqlite3.connect(self.index)) as connection:
            connection.execute('PRAGMA application_id=0')
        with self.assertRaises(core.ReportError) as failure:
            Report(self.index)
        self.assertEqual(failure.exception.stage, 'index')

    def test_changed_record_count_is_rejected(self):
        with contextlib.closing(sqlite3.connect(self.index)) as connection:
            connection.execute("DELETE FROM records WHERE kind='field'")
            connection.commit()
        with self.assertRaises(core.ReportError) as failure:
            Report(self.index)
        self.assertEqual(failure.exception.stage, 'index')

    def test_cached_views_are_rejected(self):
        with contextlib.closing(sqlite3.connect(self.index)) as connection:
            connection.execute('CREATE VIEW unexpected AS SELECT * FROM records')
            connection.commit()
        with self.assertRaises(core.ReportError) as failure:
            Report(self.index)
        self.assertEqual(failure.exception.stage, 'index')
