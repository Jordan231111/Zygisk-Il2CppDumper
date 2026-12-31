#!/usr/bin/env python3
"""Select opt-in structured reports without modifying target or verbose settings."""
import argparse
import re
import secrets
import shlex
import subprocess
import sys

MODULE = '/data/adb/modules/zygisk_il2cppdumper'


def update_script(mode, nonce):
    if mode not in ('legacy', 'structured') or not re.fullmatch('[a-zA-Z0-9]+', nonce):
        raise ValueError('Invalid report setting')
    target = MODULE + '/structured'
    temporary = MODULE + '/.structured-' + nonce
    script = f'''set -e
trap 'rm -f {temporary} || echo "reporting staging cleanup failed" >&2' EXIT
trap 'exit 1' INT TERM HUP
if [ -L {target} ] || {{ [ -e {target} ] && [ ! -f {target} ]; }}; then
    echo 'Expected a regular reporting flag' >&2
    exit 1
fi
'''
    if mode == 'structured':
        script += f'''label=$(ls -Zd {MODULE}/module.prop | awk '{{print $1}}')
case "$label" in *:*:*) ;; *) echo 'Cannot determine module SELinux label' >&2; exit 1;; esac
: > {temporary}
chmod 644 {temporary}
chcon "$label" {temporary}
mv -f {temporary} {target}
'''
    else:
        script += f'rm -f {target}\n'
    return script + f"echo 'reporting={mode}'\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('mode', choices=('legacy', 'structured'))
    args = parser.parse_args()
    adb = ['adb', '-s', args.serial]
    uid = subprocess.check_output(adb + ['shell', 'id', '-u'], text=True, timeout=15).strip()
    if not uid.isdecimal():
        raise SystemExit('Cannot determine ADB shell UID')
    script = update_script(args.mode, secrets.token_hex(8))
    command = script if uid == '0' else 'su -c ' + shlex.quote(script)
    try:
        subprocess.run(adb + ['shell', command], check=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise SystemExit('Reporting outcome unknown. Reapply the same mode; targets are unchanged.') from error
    print('Reporting configured. Force-stop and relaunch the selected app to apply.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError) as error:
        print(f'reporting=unknown {error}', file=sys.stderr)
        sys.exit(1)
