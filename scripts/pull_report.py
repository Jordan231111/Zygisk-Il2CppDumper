#!/usr/bin/env python3
"""Transfer and validate one immutable structured generation from an Android device."""
import argparse
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from reporting import ReportError, inspect_report


def transfer(serial, source, destination):
    if not source.startswith('/') or '\0' in source:
        raise ReportError('path', 'source must be an absolute device directory')
    if any(part.startswith('.pending-') for part in pathlib.PurePosixPath(source).parts):
        raise ReportError('completion', 'pending generation')
    destination = pathlib.Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ReportError('output', 'destination already exists; choose a new generation directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    helper = pathlib.Path(__file__).with_name('pull_dump.py')
    with tempfile.TemporaryDirectory(prefix='.report-transfer-', dir=destination.parent) as temporary:
        staged = pathlib.Path(temporary) / 'generation'
        staged.mkdir()
        staged.chmod(0o700)
        for name in ('dump.cs', 'declarations.jsonl', 'diagnostics.json', 'manifest.json'):
            subprocess.run([sys.executable, str(helper), '--serial', serial,
                            '--source', source.rstrip('/') + '/' + name,
                            '--output', str(staged / name)], check=True, timeout=180)
        summary = inspect_report(staged)
        if destination.exists() or destination.is_symlink():
            raise ReportError('output', 'destination appeared during transfer')
        staged.rename(destination)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--source', required=True, help='Exact reports/run-... directory from the current log')
    parser.add_argument('--output', required=True, type=pathlib.Path)
    args = parser.parse_args()
    result = transfer(args.serial, args.source, args.output)
    print(f'report=verified records={sum(result["records"].values())} path={args.output}')


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('report=cancelled', file=sys.stderr)
        sys.exit(130)
    except (ReportError, OSError, subprocess.SubprocessError) as error:
        print(f'report=failed {error}', file=sys.stderr)
        sys.exit(1)
