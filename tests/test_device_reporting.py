"""POSIX shell simulation of the Android reporting-setting helper."""
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from scripts import set_reporting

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
