"""Build and run the self-contained ARM64 test APK on an isolated emulator."""
import argparse
import os
import pathlib
import re
import secrets
import shlex
import subprocess
import tempfile
import sys
import zipfile

SOURCE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE.parents[1]))
from scripts.pull_report import transfer
PACKAGE = 'org.example.declarationfixture'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, timeout=90, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--build-dir', type=pathlib.Path, required=True)
    parser.add_argument('--translated', action='store_true')
    parser.add_argument('--zygisk', action='store_true',
                        help='Test an already installed module selecting this fixture package')
    parser.add_argument('--repeat', type=int, default=1, help='Fresh process runs, up to 20')
    parser.add_argument('--structured', action='store_true',
                        help='Verify structured output from an already configured installed module')
    args = parser.parse_args()
    if not 1 <= args.repeat <= 20:
        parser.error('--repeat must be between 1 and 20')
    if args.structured and not args.zygisk:
        parser.error('--structured requires --zygisk; direct tests already exercise both output modes')
    adb = ['adb', '-s', args.serial]
    sdk = pathlib.Path(os.environ['ANDROID_HOME'])
    jar = sdk / 'platforms/android-37.2/android.jar'
    tools = sdk / 'build-tools/37.0.0'

    def shell(*command):
        return run(*adb, 'shell', *command, stdout=subprocess.PIPE, text=True).stdout.strip()

    host = shell('getprop', 'ro.product.cpu.abi')
    bridge = shell('getprop', 'ro.dalvik.vm.native.bridge')
    abis = shell('getprop', 'ro.product.cpu.abilist').split(',')
    if 'arm64-v8a' not in abis or (args.translated and (host != 'x86_64' or bridge in ('', '0'))):
        raise SystemExit(f'ARM64 guest unavailable on {host}, bridge={bridge}')
    if not args.translated and host != 'arm64-v8a':
        raise SystemExit('Native run requires an ARM64 device')
    if 'package:' + PACKAGE in shell('pm', 'list', 'packages', PACKAGE).splitlines():
        raise SystemExit('Refusing to replace an existing fixture package')
    with tempfile.TemporaryDirectory() as work:
        root = pathlib.Path(work)
        run(tools / 'aapt2', 'link', '-o', root / 'raw.apk', '-I', jar,
            '--manifest', SOURCE / 'AndroidManifest.xml', '--min-sdk-version', '29',
            '--target-sdk-version', '37')
        run('javac', '--release', '11', '-classpath', jar, '-d', root, SOURCE / 'Fixture.java')
        run(tools / 'd8', '--lib', jar, '--min-api', '29', '--output', root,
            root / 'org/example/declarationfixture/Fixture.class')
        with zipfile.ZipFile(root / 'raw.apk', 'a', compression=zipfile.ZIP_DEFLATED) as package:
            package.write(root / 'classes.dex', 'classes.dex')
            for lib in ('libdeclaration_fixture.so', 'libil2cpp.so'):
                package.write(args.build_dir / lib, 'lib/arm64-v8a/' + lib)
        run(tools / 'zipalign', '-P', '16', '4', root / 'raw.apk', root / 'aligned.apk')
        env = {**os.environ, 'FIXTURE_PASS': secrets.token_hex(20)}
        run('keytool', '-genkeypair', '-keystore', root / 'temp.p12', '-storepass:env',
            'FIXTURE_PASS', '-alias', 'test', '-keyalg', 'RSA', '-validity', '1',
            '-dname', 'CN=Ephemeral fixture', env=env)
        apk = root / 'test.apk'
        run(tools / 'apksigner', 'sign', '--ks', root / 'temp.p12', '--ks-pass',
            'env:FIXTURE_PASS', '--out', apk, root / 'aligned.apk', env=env)
        run(*adb, 'install', '-t', '--abi', 'arm64-v8a', apk)
        try:
            for trial in range(args.repeat):
                if trial:
                    shell('pm', 'clear', PACKAGE)
                result = shell('am', 'instrument', '-w', '-r', '-e', 'guest',
                               str(args.translated).lower(), '-e', 'zygisk',
                               str(args.zygisk).lower(), PACKAGE + '/.Fixture')
                print(result, flush=True)
                expected = 'zygisk-passed' if args.zygisk else 'arm64-passed'
                if (f'INSTRUMENTATION_RESULT: fixture={expected}' not in result.splitlines()
                        or 'INSTRUMENTATION_CODE: -1' not in result.splitlines()):
                    raise SystemExit('ARM64 application fixture failed')
                if args.structured:
                    directories = [line.removeprefix('INSTRUMENTATION_RESULT: files_dir=') for line in result.splitlines()
                                   if line.startswith('INSTRUMENTATION_RESULT: files_dir=')]
                    if len(directories) != 1 or not directories[0].startswith('/data/') or not directories[0].endswith('/' + PACKAGE + '/files'):
                        raise SystemExit('Fixture did not report its own data directory')
                    files_directory = directories[0]
                    command = 'ls -1 ' + shlex.quote(files_directory + '/reports')
                    uid = shell('id', '-u')
                    if uid != '0':
                        command = 'su -c ' + shlex.quote(command)
                    generations = shell(command).splitlines()
                    if len(generations) != 1 or not re.fullmatch(r'run-[A-Za-z0-9_-]+', generations[0]):
                        raise SystemExit('Installed module did not publish exactly one clean generation')
                    local = root / f'report-{trial}'
                    summary = transfer(args.serial, files_directory + '/reports/' + generations[0], local)
                    expected_counts = dict(module=1, assembly=1, evidence=1, type=2, field=2, property=1, method=3)
                    if summary['records'] != expected_counts or summary['integrity'] != 'verified':
                        raise SystemExit('Installed-module structured report failed independent validation')
                    alias = root / f'alias-{trial}.cs'
                    run(sys.executable, SOURCE.parents[1] / 'scripts/pull_dump.py', '--serial', args.serial,
                        '--source', files_directory + '/dump.cs', '--output', alias)
                    if alias.read_bytes() != (local / 'dump.cs').read_bytes():
                        raise SystemExit('Installed-module legacy alias differs from its generation')
                    print(f'Installed-module schema, counts, relationships and hashes passed, trial={trial + 1}', flush=True)
                print(f'ARM64 fixture passed, host={host} translated={args.translated} '
                      f'bridge={bridge} zygisk={args.zygisk} trial={trial + 1}', flush=True)
        finally:
            run(*adb, 'uninstall', PACKAGE)


if __name__ == '__main__':
    main()
