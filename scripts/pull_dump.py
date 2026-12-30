#!/usr/bin/env python3
"""Pull a root-readable dump without terminal newline conversion; verify its SHA-256."""
import argparse
import hashlib
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--source', required=True, help='Absolute dump path on the Android device')
    parser.add_argument('--output', type=pathlib.Path, required=True)
    args = parser.parse_args()
    if not args.source.startswith('/') or '\0' in args.source:
        parser.error('--source must be an absolute device path')
    adb = ['adb', '-s', args.serial]
    uid = subprocess.check_output(adb + ['shell', 'id', '-u'], text=True, timeout=15).strip()
    if not uid.isdecimal():
        raise SystemExit('Cannot determine ADB shell UID')

    def root(command):
        script = command if uid == '0' else 'su -c ' + shlex.quote(command)
        return subprocess.check_output(adb + ['shell', script], text=True, timeout=60).strip()

    remote = root('mktemp -d /data/local/tmp/il2cppdumper-export.XXXXXXXXXX')
    if not re.fullmatch(r'/data/local/tmp/il2cppdumper-export\.[A-Za-z0-9]+', remote):
        raise SystemExit('Unexpected staging directory returned by device')
    staged = remote + '/dump.cs'
    published = False
    try:
        # A private staging directory keeps the copied app data accessible only
        # to root and the ADB shell. adb pull avoids su implementations using a PTY.
        root(f'''set -e
source_path={shlex.quote(args.source)}
if [ -L "$source_path" ] || [ ! -f "$source_path" ] || [ ! -s "$source_path" ]; then
    echo 'Expected a nonempty regular output file' >&2
    exit 1
fi
cp -- "$source_path" {staged}
chmod 600 {staged}
chcon -R u:object_r:shell_data_file:s0 {remote}
chown -R {uid}:{uid} {remote}
''')
        fields = root('sha256sum ' + staged).split(maxsplit=1)
        if not fields or not re.fullmatch('[0-9a-fA-F]{64}', fields[0]):
            raise SystemExit('Invalid device checksum')
        digest = fields[0].lower()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.il2cpp-export-', dir=args.output.parent) as directory:
            local = pathlib.Path(directory) / 'dump.cs'
            subprocess.run(adb + ['pull', staged, str(local)], check=True, timeout=120)
            with local.open('rb') as file:
                actual = hashlib.file_digest(file, 'sha256').hexdigest()
            if local.stat().st_size == 0:
                raise SystemExit('Empty file received; previous local output preserved')
            if actual != digest:
                raise SystemExit('Dump checksum mismatch; previous local output preserved')
            local.chmod(0o600)
            local.replace(args.output)
            published = True
    except OSError as error:
        if not published:
            raise
        print(f'WARNING local cleanup failed after verified replacement: {error}', file=sys.stderr)
    finally:
        failure = sys.exception()
        try:
            root(f'rm -f -- {staged} && rmdir {remote}')
        except (OSError, subprocess.SubprocessError) as error:
            message = f'Failed to clean the staging directory {remote}: {error}'
            if failure is not None:
                failure.add_note(message)
            # SystemExit notes are not printed by the normal interpreter exit path.
            if failure is None or isinstance(failure, SystemExit):
                print(f'WARNING cleanup=failed {message}', file=sys.stderr)
        else:
            print('cleanup=complete', file=sys.stderr)
    print(f'transfer=verified {args.output}: SHA-256 {actual}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError) as error:
        # Keep device stderr, but avoid a traceback containing a full shell
        # script for routine ADB failures. Preserve any secondary diagnostics.
        if isinstance(error, subprocess.CalledProcessError):
            reason = f'ADB exited with status {error.returncode}'
        elif isinstance(error, subprocess.TimeoutExpired):
            reason = f'ADB timed out after {error.timeout} seconds'
        else:
            reason = str(error)
        print(f'transfer=failed {reason}', file=sys.stderr)
        for note in getattr(error, '__notes__', ()):
            print(f'WARNING cleanup=failed {note}', file=sys.stderr)
        sys.exit(1)
