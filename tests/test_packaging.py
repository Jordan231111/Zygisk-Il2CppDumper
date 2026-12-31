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
spec = importlib.util.spec_from_file_location('set_targets', ROOT / 'scripts/set_targets.py')
targets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(targets)
PACKAGE = 'com.example.test'
SYMBOLS = '''   1: 0000000000008000 10 FUNC GLOBAL DEFAULT 10 zygisk_module_entry
   2: 0000000000009000 10 FUNC GLOBAL DEFAULT 10 JNI_OnLoad
   3: 0000000000000000 0 FUNC GLOBAL DEFAULT UND malloc
'''


def elf_fixture(abi, package=PACKAGE):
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
    record = b'zygisk_il2cppdumper.target=' + package.encode() + b'\0'
    raw[160:160 + len(record)] = record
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

    def verify(self, symbols=SYMBOLS, dynamic='', expect_package=PACKAGE):
        with zipfile.ZipFile(self.archive, 'w') as archive:
            for name, contents in self.files.items():
                archive.writestr(name, contents)
        with patch.object(verifier.subprocess, 'check_output',
                          side_effect=lambda command, **kwargs: dynamic if '--dynamic' in command else symbols):
            verifier.verify(self.archive, 'readelf', expect_package)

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

    def test_package_prefix_is_not_a_match(self):
        self.files['module.prop'] = self.files['module.prop'].replace(
            PACKAGE.encode(), PACKAGE.encode() + b'.debug')
        with self.assertRaisesRegex(ValueError, 'default target'):
            self.verify()

    def test_compiled_package_suffix_is_not_a_match(self):
        self.files['zygisk/x86.so'] = elf_fixture('x86', 'other.' + PACKAGE)
        with self.assertRaisesRegex(ValueError, 'compiled target'):
            self.verify()

    def test_implicit_target_checks_every_abi(self):
        self.files['zygisk/arm64-v8a.so'] = elf_fixture('arm64-v8a', 'com.stale.app')
        with self.assertRaisesRegex(ValueError, 'compiled target'):
            self.verify(expect_package=None)

    def test_unrelated_string_cannot_replace_the_target_record(self):
        self.files['zygisk/x86.so'] = elf_fixture('x86').replace(b'.target=', b'.unused=')
        with self.assertRaisesRegex(ValueError, 'compiled target'):
            self.verify()

    def test_target_record_must_be_loaded(self):
        for abi, field, word in [('x86', 52 + 16, '<I'), ('arm64-v8a', 64 + 32, '<Q')]:
            raw = bytearray(elf_fixture(abi))
            struct.pack_into(word, raw, field, 170)  # End of file-backed data splits the record.
            with self.subTest(abi=abi), patch.dict(self.files, {f'zygisk/{abi}.so': raw}):
                with self.assertRaisesRegex(ValueError, 'compiled target'):
                    self.verify()

    def test_ambiguous_target_records(self):
        self.files['zygisk/x86.so'] += b'zygisk_il2cppdumper.target=com.stale.app\0'
        with self.assertRaisesRegex(ValueError, 'compiled target'):
            self.verify()

    def test_no_executable_segment(self):
        raw = bytearray(elf_fixture('arm64-v8a'))
        struct.pack_into('<I', raw, 64 + 4, 4)
        self.files['zygisk/arm64-v8a.so'] = raw
        with self.assertRaisesRegex(ValueError, 'executable load'):
            self.verify()

    def test_unexpected_packaged_files(self):
        for name in ('verbose', 'targets.txt', 'structured', 'unmount', 'local.properties', 'extra/dump.cs'):
            with self.subTest(name=name), patch.dict(self.files, {name: b''}):
                with self.assertRaisesRegex(ValueError, 'Unexpected'):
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

    def test_symbol_name_alone_is_not_an_entry_point(self):
        for replacement in ('OBJECT GLOBAL DEFAULT 10', 'FUNC GLOBAL HIDDEN 10', 'FUNC GLOBAL DEFAULT UND'):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, 'entry point'):
                self.verify(symbols=SYMBOLS.replace('FUNC GLOBAL DEFAULT 10', replacement, 1))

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

    def install(self, path='stage', error=None):
        result = subprocess.run([shutil.which('sh'), '-c',
                                 'set -e; abort() { echo "$*" >&2; exit 1; }; '
                                 'ui_print() { echo "$*"; }; . ./customize.sh'],
                                cwd=self.root, env={**os.environ, 'NVBASE': 'oldroot', 'MODPATH': path},
                                capture_output=True, text=True, timeout=20)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, result.stderr)

    def test_invalid_existing_override_cannot_silently_enable_default(self):
        (self.old / 'targets.txt').mkdir()
        self.install(error='targets.txt')
        self.assertTrue((self.old / 'targets.txt').is_dir())

    def test_invalid_destination_cannot_swallow_override(self):
        (self.old / 'targets.txt').write_bytes(b'')
        (self.stage / 'targets.txt').mkdir()
        self.install(error='targets.txt')
        self.assertFalse((self.stage / 'targets.txt/targets.txt').exists())

    def test_stale_staged_override_does_not_select_an_unrequested_package(self):
        (self.stage / 'targets.txt').write_bytes(b'com.stale.app\n')
        self.install(error='targets.txt')
        self.assertFalse((self.old / 'targets.txt').exists())

    def test_invalid_verbose_fails_before_copying_targets(self):
        (self.old / 'targets.txt').write_bytes(b'com.example.app\n')
        (self.old / 'verbose').mkdir()
        self.install(error='verbose')
        self.assertFalse((self.stage / 'targets.txt').exists())

    def test_in_place_alias_preserves_override(self):
        (self.old / 'targets.txt').write_bytes(b'com.existing.app\n')
        self.install(path='./oldroot/modules/zygisk_il2cppdumper/')
        self.assertEqual((self.old / 'targets.txt').read_bytes(), b'com.existing.app\n')

    def test_structured_flag_is_preserved_without_changing_selection(self):
        (self.old / 'structured').touch()
        (self.old / 'targets.txt').write_bytes(b'com.existing.app\n')
        self.install()
        self.assertTrue((self.stage / 'structured').is_file())
        self.assertEqual((self.stage / 'targets.txt').read_bytes(), b'com.existing.app\n')

    def test_invalid_structured_flag_aborts_before_copying_selection(self):
        (self.old / 'structured').mkdir()
        (self.old / 'targets.txt').touch()
        self.install(error='structured')
        self.assertFalse((self.stage / 'targets.txt').exists())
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
        self.install(path='oldroot/modules/zygisk_il2cppdumper')
        self.assertEqual((self.old / 'targets.txt').read_bytes(), b'')
        self.assertTrue((self.old / 'verbose').is_file())
        self.assertFalse((self.old / 'unmount').exists())


@unittest.skipUnless(shutil.which('sh'), 'POSIX shell required for configuration tests')
class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.module = self.root / 'module'
        self.module.mkdir()
        self.selection = self.module / 'targets.txt'
        self.verbose = self.module / 'verbose'

    def update(self, verbose=None, fail_logging=False, stub="", keep_backup=False):
        upload = self.root / 'upload'
        upload.write_bytes(b'com.example.new\n')
        # Run the actual file operations with only the Android label tools stubbed.
        shell = 'ls() { echo u:object_r:fixture:s0; }\nchcon() { return 0; }\n'
        if fail_logging:
            shell += 'chcon() { case "$2" in */.verbose-*) return 1;; esac; }\n'
        shell += stub + '\n'
        with patch.object(targets, 'MODULE', 'module'):
            shell += targets.update_script('upload', 'test', verbose)
        result = subprocess.run([shutil.which('sh'), '-c', shell], cwd=self.root,
                                capture_output=True, text=True, timeout=10)
        self.assertFalse(upload.exists())
        if not keep_backup:
            self.assertEqual(list(self.module.glob('.*-test')), [])
        return result

    def test_final_publication_failure_and_interruption_restore_both_settings(self):
        for requested in ('on', 'off'):
            for failure in ('return 42', 'kill -TERM $$'):
                with self.subTest(requested=requested, failure=failure):
                    self.selection.write_bytes(b'com.previous.app\n')
                    if requested == 'off':
                        self.verbose.write_bytes(b'original')
                    else:
                        self.verbose.unlink(missing_ok=True)
                    result = self.update(requested, stub=(
                        'mv() { case "$3" in */targets.txt) ' + failure +
                        ';; *) command mv "$@";; esac; }'))
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('targets=unchanged verbose=unchanged', result.stderr)
                    self.assertEqual(self.selection.read_bytes(), b'com.previous.app\n')
                    self.assertEqual(self.verbose.exists(), requested == 'off')
                    if requested == 'off':
                        self.assertEqual(self.verbose.read_bytes(), b'original')
                    self.assertEqual(self.update(requested).returncode, 0)
                    self.assertEqual(self.selection.read_bytes(), b'com.example.new\n')
                    self.assertEqual(self.verbose.exists(), requested == 'on')

    def test_rollback_failure_reports_committed_subset_and_keeps_backup(self):
        self.verbose.write_bytes(b'original')
        self.selection.touch()
        stub = ('mv() { case "$3" in */targets.txt|*/verbose) return 1;; '
                '*) command mv "$@";; esac; }')
        result = self.update('off', stub=stub, keep_backup=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('targets=unchanged verbose=off', result.stderr)
        self.assertIn('rollback failed', result.stderr)
        self.assertFalse(self.verbose.exists())
        self.assertEqual(self.selection.read_bytes(), b'')
        self.assertEqual((self.module / '.verbose-test').read_bytes(), b'original')

    def test_failed_rename_of_logging_flag_preserves_missing_override(self):
        result = self.update('on', stub='mv() { return 39; }')
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.selection.exists())
        self.assertFalse(self.verbose.exists())

    def test_directory_is_not_a_successful_replacement(self):
        self.selection.mkdir()
        result = self.update()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('targets.txt', result.stderr)
        self.assertEqual(list(self.selection.iterdir()), [])

    def test_logging_failure_preserves_disabled_selection(self):
        self.selection.touch()
        self.assertNotEqual(self.update('on', fail_logging=True).returncode, 0)
        self.assertEqual(self.selection.read_bytes(), b'')
        self.assertFalse(self.verbose.exists())

    def test_logging_change_rejects_directory_before_selection_changes(self):
        self.selection.write_bytes(b'com.existing.app\n')
        self.verbose.mkdir()
        for state in ('on', 'off'):
            with self.subTest(state=state):
                self.assertNotEqual(self.update(state).returncode, 0)
                self.assertEqual(self.selection.read_bytes(), b'com.existing.app\n')

    def test_update_preserves_logging_unless_requested(self):
        self.verbose.touch()
        for state, expected in ((None, True), ('off', False), ('on', True)):
            with self.subTest(state=state):
                self.selection.write_bytes(b'com.existing.app\n')
                result = self.update(state)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.selection.read_bytes(), b'com.example.new\n')
                self.assertEqual(self.verbose.is_file(), expected)


if __name__ == '__main__':
    unittest.main()
