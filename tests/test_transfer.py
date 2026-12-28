"""Exercise local replacement and failure cleanup without a device."""
import hashlib
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'scripts/pull_dump.py'
spec = importlib.util.spec_from_file_location('pull_dump', SCRIPT)
transfer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transfer)


class TransferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = pathlib.Path(temp.name) / 'previous.cs'
        self.output.write_bytes(b'previous')
        self.remote = '/data/local/tmp/il2cppdumper-export.123456789A'
        self.payload = b'one\r\ntwo\n'
        self.checksum = hashlib.sha256(self.payload).hexdigest()
        self.cleaned = False
        self.fail_cleanup = False

    def shell(self, command, **kwargs):
        if command[-2:] == ['id', '-u']:
            return '0\n'
        script = command[-1]
        if script.startswith('mktemp '):
            return self.remote + '\n'
        if script.startswith('set -e'):
            return ''
        if script.startswith('sha256sum '):
            return self.checksum
        if script.startswith('rm '):
            self.cleaned = True
            if self.fail_cleanup:
                raise subprocess.CalledProcessError(1, command)
            return ''
        self.fail(f'Unexpected device command: {command}')

    def pull(self, command, **kwargs):
        pathlib.Path(command[-1]).write_bytes(self.payload)

    def collect(self):
        argv = [str(SCRIPT), '--serial', 'test', '--source', '/test/files/dump.cs',
                '--output', str(self.output)]
        with patch.object(sys, 'argv', argv), \
             patch.object(subprocess, 'check_output', side_effect=self.shell), \
             patch.object(subprocess, 'run', side_effect=self.pull), patch('builtins.print'):
            transfer.main()

    def test_valid_transfer_preserves_bytes(self):
        self.collect()
        self.assertEqual(self.output.read_bytes(), self.payload)
        self.assertTrue(self.cleaned)

    def test_empty_checksum_keeps_previous_file(self):
        self.checksum = ''
        with self.assertRaisesRegex(SystemExit, 'Invalid device checksum'):
            self.collect()
        self.assertEqual(self.output.read_bytes(), b'previous')
        self.assertTrue(self.cleaned)

    def test_empty_transfer_with_valid_digest_keeps_previous_file(self):
        self.payload = b''
        self.checksum = hashlib.sha256(self.payload).hexdigest()
        with self.assertRaisesRegex(SystemExit, 'Empty file'):
            self.collect()
        self.assertEqual(self.output.read_bytes(), b'previous')
        self.assertTrue(self.cleaned)

    def test_corrupt_transfer_is_reported_even_if_cleanup_fails(self):
        self.payload = b'corrupt'
        self.fail_cleanup = True
        with self.assertRaisesRegex(SystemExit, 'checksum mismatch') as error:
            self.collect()
        self.assertTrue(self.cleaned)
        self.assertIn('staging directory', error.exception.__notes__[0])
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])
        self.assertEqual(self.output.read_bytes(), b'previous')

    def test_unexpected_staging_path_is_never_removed(self):
        self.remote = '/data/local/tmp'
        with self.assertRaisesRegex(SystemExit, 'Unexpected staging'):
            self.collect()
        self.assertFalse(self.cleaned)
        self.assertEqual(self.output.read_bytes(), b'previous')
