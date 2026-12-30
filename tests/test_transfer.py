"""Exercise local replacement and failure cleanup without a device."""
import hashlib
import importlib.util
import os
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

    @unittest.skipIf(os.name == 'nt', 'POSIX executable fixture')
    def test_cli_reports_transfer_and_cleanup_outcomes(self):
        adb = self.output.parent / 'adb'
        adb.write_text("""#!/bin/sh
case "$3 $4" in
    'shell id') echo 0;;
    'shell mktemp '*) echo /data/local/tmp/il2cppdumper-export.ABCD;;
    'shell set -e'*)
        if [ "$SCENARIO" = rejected ]; then
            echo 'Expected a nonempty regular output file' >&2
            exit 17
        fi
        exit 0;;
    'shell sha256sum '*) echo "$CHECKSUM";;
    'shell rm '*) exit 4;;
    'pull '*) printf 'one\\r\\ntwo\\n' > "$5";;
    *) exit 3;;
esac
""")
        adb.chmod(0o700)
        for scenario in ('checksum', 'rejected', 'verified'):
            with self.subTest(scenario=scenario):
                ok = scenario == 'verified'
                env = {**os.environ, 'SCENARIO': scenario,
                       'CHECKSUM': self.checksum if ok else 'a' * 64,
                       'PATH': str(adb.parent) + os.pathsep + os.environ['PATH']}
                result = subprocess.run(
                    [sys.executable, '-W', 'error', '-O', str(SCRIPT), '--serial', 'fixture',
                     '--source', '/example/dump.cs', '--output', str(self.output)],
                    env=env, text=True, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
                self.assertIn('staging directory', result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                if ok:
                    self.assertIn(self.checksum, result.stdout)
                    self.assertIn('transfer=verified', result.stdout)
                elif scenario == 'rejected':
                    self.assertIn('Expected a nonempty regular output file', result.stderr)
                    self.assertIn('transfer=failed ADB exited with status 17', result.stderr)
                else:
                    self.assertIn('checksum mismatch', result.stderr)
                self.assertEqual(self.output.read_bytes(), self.payload if ok else b'previous')
                self.assertEqual(sorted(self.output.parent.iterdir()), sorted([self.output, adb]))

    def test_unexpected_staging_path_is_never_removed(self):
        self.remote = '/data/local/tmp'
        with self.assertRaisesRegex(SystemExit, 'Unexpected staging'):
            self.collect()
        self.assertFalse(self.cleaned)
        self.assertEqual(self.output.read_bytes(), b'previous')
