"""A partial or semantically corrupt generation must never be published locally."""
import hashlib
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from reporting import ReportError
from scripts import pull_report
from tests.test_reporting import fixture


class ReportTransferTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.source = self.root / 'device'
        self.source.mkdir()
        self.output = self.root / 'received'
        rows = fixture()
        (self.source / 'dump.cs').write_text('public class Example {}\n', encoding='utf-8')
        (self.source / 'declarations.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        (self.source / 'diagnostics.json').write_text(json.dumps(dict(schema=1, counts=rows[-1]['counts'])), encoding='utf-8')
        files = {}
        for path in self.source.iterdir():
            data = path.read_bytes()
            files[path.name] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        (self.source / 'manifest.json').write_text(json.dumps(dict(schema=1, status='complete',
            counts=rows[-1]['counts'], records=len(rows), files=files)), encoding='utf-8')

    def fake_transfer(self, command, **unused):
        source = pathlib.PurePosixPath(command[command.index('--source') + 1]).name
        target = pathlib.Path(command[command.index('--output') + 1])
        shutil.copyfile(self.source / source, target)

    def test_complete_generation_validates_and_publishes(self):
        with patch.object(pull_report.subprocess, 'run', side_effect=self.fake_transfer):
            result = pull_report.transfer('fixture', '/app/files/reports/run-owned', self.output)
        self.assertEqual(result['integrity'], 'verified')
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), sorted(p.name for p in self.source.iterdir()))
        self.assertEqual(list(self.root.glob('.report-transfer-*')), [])

    def test_partial_transfer_cleans_staging_and_existing_output_is_refused(self):
        def fail(command, **options):
            if 'diagnostics.json' in command[command.index('--source') + 1]:
                raise subprocess.CalledProcessError(1, command)
            self.fake_transfer(command, **options)
        with patch.object(pull_report.subprocess, 'run', side_effect=fail):
            with self.assertRaises(subprocess.CalledProcessError):
                pull_report.transfer('fixture', '/app/files/reports/run-owned', self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('.report-transfer-*')), [])
        self.output.mkdir()
        (self.output / 'original').write_bytes(b'keep')
        with self.assertRaises(ReportError):
            pull_report.transfer('fixture', '/app/files/reports/run-owned', self.output)
        self.assertEqual((self.output / 'original').read_bytes(), b'keep')

    def test_corrupt_generation_fails_before_publication(self):
        (self.source / 'dump.cs').write_bytes(b'changed')
        with patch.object(pull_report.subprocess, 'run', side_effect=self.fake_transfer):
            with self.assertRaises(ReportError) as error:
                pull_report.transfer('fixture', '/app/files/reports/run-owned', self.output)
        self.assertEqual(error.exception.stage, 'integrity')
        self.assertFalse(self.output.exists())

    def test_pending_generation_is_not_published_even_with_valid_content(self):
        from reporting import inspect_report
        pending = self.root / '.pending-fixture'
        shutil.copytree(self.source, pending)
        with self.assertRaises(ReportError) as local:
            inspect_report(pending)
        self.assertEqual(local.exception.stage, 'completion')
        with patch.object(pull_report.subprocess, 'run') as adb:
            with self.assertRaises(ReportError) as remote:
                pull_report.transfer('fixture', '/app/files/reports/.pending-fixture', self.output)
        self.assertEqual(remote.exception.stage, 'completion')
        adb.assert_not_called()
        self.assertFalse(self.output.exists())
