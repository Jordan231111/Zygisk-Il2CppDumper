#!/usr/bin/env python3
"""Run synthetic native tests on an explicitly selected, authorized Android device."""
import argparse
import pathlib
import secrets
import shlex
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--serial', required=True)
parser.add_argument('--build-dir', type=pathlib.Path, required=True)
args = parser.parse_args()
adb = ['adb', '-s', args.serial]
executables = ['lifecycle_tests', 'format_tests', 'core_tests', 'output_exception_tests', 'elf_tests', 'runtime_tests']
files = executables + ['libil2cpp.so', 'librenamed_runtime.so',
         'libhidden_runtime.so', 'libmissing_runtime.so', 'libcapabilities_runtime.so',
         'libcalibration_runtime.so', 'libgot_runtime.so']
for name in files:
    if not (args.build_dir / name).is_file():
        parser.error(f'Missing {args.build_dir / name}; build the Android CMake test project first')
commands = [
    ['./lifecycle_tests'], ['./format_tests'], ['./core_tests'], ['./output_exception_tests'], ['./elf_tests'],
    ['./runtime_tests', './libil2cpp.so', '0'],
    ['./runtime_tests', './libil2cpp.so', '2'], ['./runtime_tests', './libil2cpp.so', '4'],
    ['./runtime_tests', './librenamed_runtime.so', '0'], ['./runtime_tests', './librenamed_runtime.so', '3'],
    ['./runtime_tests', './libhidden_runtime.so', '0'], ['./runtime_tests', './libmissing_runtime.so', '5'],
    ['./runtime_tests', './libil2cpp.so', '0', '--maps'],
    ['./runtime_tests', './libcapabilities_runtime.so', '0'],
    ['./runtime_tests', './libcalibration_runtime.so', '0'],
    ['./runtime_tests', './libil2cpp.so', '6'],
    ['./runtime_tests', './libil2cpp.so', '7'],
    ['./runtime_tests', './libil2cpp.so', '8'],
    ['./runtime_tests', './libil2cpp.so', '9'],  # Header-only output must preserve the old file.
    ['./runtime_tests', './libgot_runtime.so', '0'],
    ['./runtime_tests', './libgot_runtime.so', '4'],
    *(['./runtime_tests', './libil2cpp.so', str(mode)] for mode in range(10, 35)),
]
subprocess.run(adb + ['shell', 'getprop ro.build.version.sdk; getprop ro.product.cpu.abilist; getprop ro.dalvik.vm.native.bridge; getconf PAGE_SIZE'],
               check=True, timeout=15)
# Isolate runs so different ABI builds can never pick up one another's files.
remote = '/data/local/tmp/il2cpp-dumper-tests-' + secrets.token_hex(8)
subprocess.run(adb + ['shell', 'mkdir', '-m', '700', remote], check=True, timeout=15)
try:
    subprocess.run(adb + ['push', *[str(args.build_dir / name) for name in files], remote + '/'],
                   check=True, timeout=120)
    subprocess.run(adb + ['shell', f'cd {remote} && chmod 700 {shlex.join(executables)}'],
                   check=True, timeout=15)
    for command in commands:
        script = f'cd {remote} && export TMPDIR={remote} LD_LIBRARY_PATH=. && {shlex.join(command)}'
        subprocess.run(adb + ['shell', script], check=True, timeout=30)
finally:
    failure = sys.exception()
    cleanup = f'cd {remote} && rm -f {shlex.join(files)} && cd .. && rmdir {remote}'
    try:
        subprocess.run(adb + ['shell', cleanup], check=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as error:
        if failure is None:
            raise
        failure.add_note(f'Also failed to clean the test directory {remote}: {error}')
print(f'All synthetic native tests passed on {args.serial}')
