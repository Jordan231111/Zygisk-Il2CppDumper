#!/usr/bin/env python3
"""Run synthetic native tests on an explicitly selected, authorized Android device."""
import argparse
import pathlib
import secrets
import shlex
import subprocess
import sys
import tempfile
import json

from jsonschema import Draft202012Validator

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from reporting import inspect_report
from reporting.core import parse_json

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--serial', required=True)
parser.add_argument('--build-dir', type=pathlib.Path, required=True)
args = parser.parse_args()
adb = ['adb', '-s', args.serial]
executables = ['lifecycle_tests', 'format_tests', 'core_tests', 'output_exception_tests', 'report_tests', 'exception_tests', 'elf_tests', 'runtime_tests']
files = executables + ['libil2cpp.so', 'librenamed_runtime.so',
         'libhidden_runtime.so', 'libmissing_runtime.so', 'libcapabilities_runtime.so',
         'libcalibration_runtime.so', 'libgot_runtime.so']
for name in files:
    if not (args.build_dir / name).is_file():
        parser.error(f'Missing {args.build_dir / name}; build the Android CMake test project first')
commands = [
    ['./lifecycle_tests'], ['./format_tests'], ['./core_tests'], ['./output_exception_tests'], ['./report_tests'], ['./exception_tests'], ['./elf_tests'],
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
commands += [command + ['--structured'] for command in commands if command[0] == './runtime_tests']
commands += [['./runtime_tests', './libil2cpp.so', '35', '--structured']]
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
    # Independently consume a native generation on the host. Native assertions
    # alone cannot establish that the serializer and schema agree.
    command = ['./runtime_tests', './libil2cpp.so', '10', '--structured', '--keep']
    script = f'cd {remote} && export TMPDIR={remote} LD_LIBRARY_PATH=. && {shlex.join(command)}'
    output = subprocess.check_output(adb + ['shell', script], text=True, timeout=30)
    roots = [line.removeprefix('OUTPUT_ROOT=') for line in output.splitlines() if line.startswith('OUTPUT_ROOT=')]
    if len(roots) != 1 or not roots[0].startswith(remote + '/il2cpp-runtime-'):
        raise RuntimeError('Missing or invalid structured fixture path')
    with tempfile.TemporaryDirectory(prefix='report-device-') as temp:
        local = pathlib.Path(temp) / 'fixture'
        subprocess.run(adb + ['pull', roots[0], str(local)], check=True, timeout=60)
        generations = list((local / 'files/reports').iterdir())
        if len(generations) != 1:
            raise RuntimeError('Unexpected fixture generation count')
        bundle = generations[0]
        summary = inspect_report(bundle)
        if summary['records'] != dict(module=1, evidence=1, assembly=1, type=2, field=15, property=8, method=3):
            raise RuntimeError(f'Structured fixture counts: {summary}')
        if (bundle / 'dump.cs').read_bytes() != (local / 'files/dump.cs').read_bytes():
            raise RuntimeError('Structured and legacy C# differ')
        records = [parse_json(line) for line in (bundle / 'declarations.jsonl').read_bytes().splitlines()]
        schema_root = pathlib.Path(__file__).resolve().parents[1] / 'schemas'
        schema = json.loads((schema_root / 'report-v1.schema.json').read_text())
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        for record in records:
            validator.validate(record)
        manifest_schema = json.loads((schema_root / 'manifest-v1.schema.json').read_text())
        Draft202012Validator.check_schema(manifest_schema)
        Draft202012Validator(manifest_schema).validate(json.loads((bundle / 'manifest.json').read_text()))
        module = next(r for r in records if r['kind'] == 'module')
        for method in (r for r in records if r['kind'] == 'method'):
            va, rva, offset = (int(method[k], 16) for k in ('va', 'rva', 'file_offset'))
            if va != int(module['load_bias'], 16) + rva or method['module'] != module['id']:
                raise RuntimeError('Native module/address association mismatch')
            position = rva & ~1 if method['isa'] == 'thumb' else rva
            matching = [s for s in module['segments'] if s['kind'] == 1 and
                        int(s['vaddr'], 16) <= position < int(s['vaddr'], 16) + int(s['file_size'], 16)]
            if not any(offset == int(s['offset'], 16) + position - int(s['vaddr'], 16) for s in matching):
                raise RuntimeError('Method file offset does not match program headers')
        fields = {r['name']: r for r in records if r['kind'] == 'field'}
        if fields['Biggest']['value']['data'] != 'ffffffffffffffff' or fields['Biggest']['value']['literal'] != str(2**64 - 1):
            raise RuntimeError('Unsigned constant lost precision')
        if fields['Nothing']['value']['state'] != 'null' or fields['Empty']['value']['data'] != '':
            raise RuntimeError('Null and empty constants confused')
        if fields['Text']['value']['data'] != '78000a0022000000' or '名字😀' not in fields:
            raise RuntimeError('UTF-16 value or UTF-8 name changed')
        props = [r for r in records if r['kind'] == 'property']
        if len([p for p in props if p['name'] == 'Item']) != 2:
            raise RuntimeError('Overloaded property omitted')
        prop = next(p for p in props if p['name'] == 'Name')
        if prop['getter_flags'] & 7 != 6 or prop['setter_flags'] & 7 != 1:
            raise RuntimeError('Independent accessor visibility lost')
        if prop['flags'] != 0x200 or prop['declaration_flags'] & 7 != 6:
            raise RuntimeError('Raw property flags and derived declaration flags confused')
        for prop in props:
            if prop['reason'] and prop['declaration_flags'] is not None:
                raise RuntimeError('Unavailable property visibility represented as a real flag')
        tokens = {r['token'] for r in records if r['kind'] == 'method'}
        if tokens != {0x06000001, 0x06000002, 0x06000003}:
            raise RuntimeError('Method tokens lost')
        print('Structured fixture verified independently: counts, identities, hashes, values and accessors')
finally:
    failure = sys.exception()
    # This random directory was exclusively created by this invocation.
    cleanup = f'rm -rf {shlex.quote(remote)}'
    try:
        subprocess.run(adb + ['shell', cleanup], check=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as error:
        if failure is None:
            raise
        failure.add_note(f'Also failed to clean the test directory {remote}: {error}')
print(f'All synthetic native tests passed on {args.serial}')
