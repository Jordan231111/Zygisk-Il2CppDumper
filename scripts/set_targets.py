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
    option = f'{module}/.verbose-{nonce}'
    script = f'''set -e
change=none
publishing=no
finish() {{
    rc=$?
    trap - EXIT
    trap '' INT TERM HUP
    set +e
    keep=no
    if [ "$publishing" = yes ] && [ ! -e {staged} ]; then
        # The rename completed, even if a signal arrived immediately after it.
        echo 'targets=published verbose={verbose or "unchanged"}' >&2
        rc=0
    else
        status=unchanged
        if [ "$change" = on ] && [ -f {module}/verbose ]; then
            rm -f {module}/verbose || status=on
        elif [ "$change" = off ] && [ -f {option} ]; then
            mv -f {option} {module}/verbose || {{ status=off; keep=yes; }}
        fi
        if [ "$status" != unchanged ]; then
            echo 'verbose rollback failed' >&2
            if [ "$keep" = yes ]; then echo 'original flag retained at {option}' >&2; fi
        fi
        echo "targets=unchanged verbose=$status" >&2
        if [ "$rc" -eq 0 ]; then rc=1; fi
    fi
    rm -f {remote} {staged} || echo 'configuration staging cleanup failed' >&2
    if [ "$keep" = no ]; then
        rm -f {option} || echo 'verbose staging cleanup failed' >&2
    fi
    exit "$rc"
}}
trap finish EXIT
trap 'exit 1' INT TERM HUP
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
        script += f'''if [ ! -f {module}/verbose ]; then
    : > {option}
    chmod 644 {option}
    chcon "$label" {option}
    change=on
    mv -f {option} {module}/verbose
fi
'''
    elif verbose == 'off':
        script += f'''if [ -f {module}/verbose ]; then
    change=off
    mv -f {module}/verbose {option}
fi
'''
    return script + f'publishing=yes\nmv -f {staged} {module}/targets.txt\n'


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
    try:
        subprocess.run(adb + ['shell', command], check=True, timeout=30)
    except subprocess.CalledProcessError as error:
        raise SystemExit('Configuration command failed. Check the device status above. '
                         'Without a status the result is unknown. Reapply the same settings.') from error
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f'Configuration outcome unknown. Reapply the same settings. {error}') from error
    print('Targets configured. Force-stop and relaunch the selected app to apply.')


if __name__ == '__main__':
    main()
