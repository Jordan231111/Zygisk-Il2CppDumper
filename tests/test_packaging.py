"""Regression coverage for installable ZIP validation and configuration upgrades."""
import importlib.util
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('verify_module', ROOT / 'scripts/verify_module.py')
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)
PACKAGE = 'com.example.test'
SYMBOLS = '''   1: 0000000000008000 10 FUNC GLOBAL DEFAULT 10 zygisk_module_entry
   2: 0000000000009000 10 FUNC GLOBAL DEFAULT 10 JNI_OnLoad
   3: 0000000000000000 0 FUNC GLOBAL DEFAULT UND malloc
'''


def elf_fixture(abi):
    elf_class, machine = verifier.ABIS[abi]
    raw = bytearray(256)
    raw[:7] = b'\x7fELF' + bytes([elf_class, 1, 1])
    struct.pack_into('<HHI', raw, 16, 3, machine, 1)
    if elf_class == 2:
        struct.pack_into('<Q', raw, 32, 64)
        struct.pack_into('<HHH', raw, 52, 64, 56, 1)
        struct.pack_into('<II6Q', raw, 64, 1, 5, 0, 0, 0, 256, 256, 16384)
    else:
        struct.pack_into('<I', raw, 28, 52)
        struct.pack_into('<HHH', raw, 40, 52, 32, 1)
        struct.pack_into('<8I', raw, 52, 1, 0, 0, 0, 256, 256, 5, 4096)
    raw[200:200 + len(PACKAGE) + 1] = PACKAGE.encode() + b'\0'
    return bytes(raw)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.archive = pathlib.Path(temporary.name) / 'module.zip'
        self.files = {name: b'fixture\n' for name in verifier.REQUIRED}
        self.files['module.prop'] = (f'id=zygisk_il2cppdumper\nname=Dumper\nversion=v1.5.0\n'
                                     f'versionCode=7\nauthor=Example\ndescription=Default target: {PACKAGE}.\n').encode()
        self.files.update({f'zygisk/{abi}.so': elf_fixture(abi) for abi in verifier.ABIS})

    def verify(self, symbols=SYMBOLS, dynamic=''):
        with zipfile.ZipFile(self.archive, 'w') as archive:
            for name, contents in self.files.items():
                archive.writestr(name, contents)
        with patch.object(verifier.subprocess, 'check_output',
                          side_effect=lambda command, **kwargs: dynamic if '--dynamic' in command else symbols):
            verifier.verify(self.archive, 'readelf', PACKAGE)

    def test_valid_four_abi_archive(self):
        self.verify()

    def test_missing_abi(self):
        del self.files['zygisk/x86.so']
        with self.assertRaisesRegex(ValueError, 'ABI'):
            self.verify()

    def test_wrong_compiled_target(self):
        self.files['zygisk/x86.so'] = self.files['zygisk/x86.so'].replace(PACKAGE.encode(), b'x' * len(PACKAGE))
        with self.assertRaisesRegex(ValueError, 'compiled target'):
            self.verify()

    def test_wrong_description_target(self):
        self.files['module.prop'] = self.files['module.prop'].replace(PACKAGE.encode(), b'com.other.app')
        with self.assertRaisesRegex(ValueError, 'default target'):
            self.verify()

    def test_retired_option(self):
        self.files['module.prop'] += b'unmountModules=true\n'
        with self.assertRaisesRegex(ValueError, 'Obsolete'):
            self.verify()

    def test_duplicate_property(self):
        self.files['module.prop'] += b'id=other\n'
        with self.assertRaisesRegex(ValueError, 'duplicate property'):
            self.verify()

    def test_windows_script_newlines(self):
        self.files['customize.sh'] = b'#!/system/bin/sh\r\n'
        with self.assertRaisesRegex(ValueError, 'LF text'):
            self.verify()

    def test_path_traversal(self):
        self.files['../outside'] = b'data'
        with self.assertRaisesRegex(ValueError, 'Unsafe ZIP path'):
            self.verify()

    def test_duplicate_members(self):
        self.verify()
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(self.archive, 'a') as archive:
                archive.writestr('module.prop', self.files['module.prop'])
        with self.assertRaisesRegex(ValueError, 'Duplicate ZIP'):
            verifier.verify(self.archive, 'unused')

    def test_aliased_member(self):
        self.files['./module.prop'] = b'id=other\n'
        with self.assertRaisesRegex(ValueError, 'Noncanonical'):
            self.verify()

    def test_missing_bridge_entry(self):
        with self.assertRaisesRegex(ValueError, 'entry point'):
            self.verify(symbols=SYMBOLS.replace('JNI_OnLoad', 'another_symbol'))

    def test_leaked_weak_export(self):
        with self.assertRaisesRegex(ValueError, 'leaked exports'):
            self.verify(symbols=SYMBOLS + '4: 001000 10 FUNC WEAK DEFAULT 10 leaked\n')

    def test_shared_runtime(self):
        with self.assertRaisesRegex(ValueError, r'static C\+\+'):
            self.verify(dynamic='NEEDED libc++_shared.so')

    def test_leaked_unique_export(self):
        with self.assertRaisesRegex(ValueError, 'leaked exports'):
            self.verify(symbols=SYMBOLS + '4: 001000 8 OBJECT UNIQUE DEFAULT 10 leaked\n')

    def test_truncated_elf(self):
        self.files['zygisk/x86_64.so'] = elf_fixture('x86_64')[:80]
        with self.assertRaisesRegex(ValueError, 'program headers outside'):
            self.verify()

    def test_bad_64bit_alignment(self):
        raw = bytearray(elf_fixture('arm64-v8a'))
        struct.pack_into('<Q', raw, 64 + 48, 4096)
        self.files['zygisk/arm64-v8a.so'] = raw
        with self.assertRaisesRegex(ValueError, '16 KB'):
            self.verify()

    def test_optimized_cli_rejects_empty_archive(self):
        with zipfile.ZipFile(self.archive, 'w'):
            pass
        result = subprocess.run([sys.executable, '-O', str(ROOT / 'scripts/verify_module.py'),
                                 str(self.archive), '--readelf', sys.executable],
                                capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Wrong ABI payloads', result.stderr)


@unittest.skipUnless(shutil.which('sh'), 'POSIX shell required for installer tests')
class InstallerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.old = self.root / 'oldroot/modules/zygisk_il2cppdumper'
        self.old.mkdir(parents=True)
        self.stage = self.root / 'stage'
        self.stage.mkdir()
        shutil.copyfile(ROOT / 'template/magisk_module/customize.sh', self.root / 'customize.sh')

    def install(self, in_place=False):
        path = 'oldroot/modules/zygisk_il2cppdumper' if in_place else 'stage'
        result = subprocess.run([shutil.which('sh'), '-c',
                                 'set -e; abort() { echo "$*" >&2; exit 1; }; '
                                 'ui_print() { echo "$*"; }; . ./customize.sh'],
                                cwd=self.root, env={**os.environ, 'NVBASE': 'oldroot', 'MODPATH': path},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_fresh_install_has_no_unmount_flag(self):
        self.install()
        self.assertFalse((self.stage / 'unmount').exists())

    def test_staged_upgrade_preserves_selection_and_verbose(self):
        for name, content in [('targets.txt', b'com.example.first\n'), ('verbose', b''), ('unmount', b'')]:
            (self.old / name).write_bytes(content)
        self.install()
        self.assertEqual((self.stage / 'targets.txt').read_bytes(), b'com.example.first\n')
        self.assertTrue((self.stage / 'verbose').is_file())
        self.assertFalse((self.stage / 'unmount').exists())
        self.assertTrue((self.old / 'unmount').exists())  # Active version is untouched before reboot.

    def test_in_place_upgrade_preserves_empty_selection(self):
        (self.old / 'targets.txt').write_bytes(b'')
        (self.old / 'verbose').touch()
        (self.old / 'unmount').touch()
        self.install(in_place=True)
        self.assertEqual((self.old / 'targets.txt').read_bytes(), b'')
        self.assertTrue((self.old / 'verbose').is_file())
        self.assertFalse((self.old / 'unmount').exists())


if __name__ == '__main__':
    unittest.main()
