#!/usr/bin/env python3
"""Configure this module's exact targets and preserve its installed SELinux label."""
import argparse
import pathlib
import re
import secrets
import shlex
import subprocess
import tempfile

MODULE = '/data/adb/modules/zygisk_il2cppdumper'
TARGET = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+(?::(?:\*|[A-Za-z0-9_.]+))?')


def update_script(remote, nonce, verbose):
    """Keep user-provided package names in the file, outside the shell program."""
    module = MODULE
    staged = module + '/.targets-' + nonce
    destinations = f'{module}/targets.txt'
    if verbose is not None:
        destinations += f' {module}/verbose'
    script = f'''set -e
trap 'rm -f {remote} {staged} {module}/.verbose-{nonce}' EXIT
# mv treats a directory destination as a request to move *into* it.
for dest in {destinations}; do
    if [ -L "$dest" ] || {{ [ -e "$dest" ] && [ ! -f "$dest" ]; }}; then
        echo "Expected a regular file at $dest" >&2
        exit 1
    fi
done
label=$(ls -Zd {module}/module.prop | awk '{{print $1}}')
case "$label" in *:*:*) ;; *) echo 'Cannot determine module SELinux label' >&2; exit 1;; esac
cp {remote} {staged}
chmod 644 {staged}
chcon "$label" {staged}
'''
    if verbose == 'on':
        option = f'{module}/.verbose-{nonce}'
        script += f': > {option}\nchmod 644 {option}\nchcon "$label" {option}\nmv -f {option} {module}/verbose\n'
    elif verbose == 'off':
        script += f'rm -f {module}/verbose\n'
    # Publish the selection only after any requested logging change succeeds.
    return script + f'mv -f {staged} {module}/targets.txt\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--verbose', choices=['on', 'off'], help='Enable or disable per-image diagnostics')
    parser.add_argument('targets', nargs='+', help='Exact package/process names; PACKAGE:* opts into secondary processes')
    args = parser.parse_args()
    if any(not TARGET.fullmatch(target) for target in args.targets):
        parser.error('Invalid package/process name')
    contents = ('\n'.join(args.targets) + '\n').encode('utf-8')
    if len(contents) > 4096:
        parser.error('Target configuration exceeds 4 KB')
    adb = ['adb', '-s', args.serial]
    uid = subprocess.check_output(adb + ['shell', 'id', '-u'], text=True, timeout=15).strip()
    if not uid.isdecimal():
        raise SystemExit('Cannot determine ADB shell UID')
    nonce = secrets.token_hex(8)
    remote = '/data/local/tmp/il2cppdumper-targets-' + nonce + '.txt'
    script = update_script(remote, nonce, args.verbose)
    command = script if uid == '0' else 'su -c ' + shlex.quote(script)
    with tempfile.TemporaryDirectory() as directory:
        file = pathlib.Path(directory) / 'targets.txt'
        file.write_bytes(contents)
        subprocess.run(adb + ['push', str(file), remote], check=True, timeout=30)
    subprocess.run(adb + ['shell', command], check=True, timeout=30)
    print('Targets configured. Force-stop and relaunch the selected app to apply.')


if __name__ == '__main__':
    main()
