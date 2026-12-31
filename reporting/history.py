"""Numbered immutable report history with explicit, validated retention."""
import contextlib
import errno
import hashlib
import os
import pathlib
import re
import secrets
import stat
import tempfile
import time

from . import core
from .query import encode

STATE = '.il2cpp-history.json'
ENTRY = 'history-entry.json'
NAME = re.compile(r'report-([0-9]{8})')


def validate_payloads(files):
    core.require(isinstance(files, dict) and set(files) in ({'declarations.jsonl'}, core.FILES | {'manifest.json'}),
                 'history', 'unexpected stored payloads')
    for name, item in files.items():
        core.require(isinstance(item, dict) and core.integer(item.get('bytes')) and
                     isinstance(item.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', item['sha256']),
                     'history', 'invalid payload identity for ' + name)


@contextlib.contextmanager
def locked(root):
    root = pathlib.Path(root)
    core.require(not root.is_symlink(), 'history', 'linked history directory')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / '.il2cpp-history.lock'
    core.require(not path.is_symlink(), 'history', 'linked history lock')
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0), 0o600)
    acquired = False
    try:
        core.require(stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_size <= 64, 'history', 'invalid history lock')
        deadline = time.monotonic() + 10
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN) or time.monotonic() >= deadline:
                    raise core.ReportError('history', 'history is busy or cannot be locked') from error
                time.sleep(0.05)
        os.lseek(fd, 0, os.SEEK_SET)
        marker = os.read(fd, 64)
        core.require(marker in (b'', b'il2cpp-history-lock/1\n'), 'history', 'unknown lock file')
        if not marker:
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, b'il2cpp-history-lock/1\n')
            os.fsync(fd)
        yield root
    finally:
        if acquired:
            if os.name == 'nt':
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def read_json(path, limit=65536):
    with core.checked_file(path, limit) as file:
        return core.parse_json(file.read(limit + 1))


def write_state(root, value):
    with tempfile.TemporaryDirectory(prefix='.history-state-', dir=root) as temporary:
        path = pathlib.Path(temporary) / STATE
        with path.open('w', encoding='utf-8', newline='\n') as file:
            file.write(encode(value) + '\n')
            file.flush()
            os.fsync(file.fileno())
        path.chmod(0o600)
        core.require(not (root / STATE).is_symlink(), 'history', 'linked history state')
        path.replace(root / STATE)


def entries(root, *, verify=False):
    result = []
    marker_bytes = 0
    root = pathlib.Path(root)
    if not root.exists():
        return result
    core.require(root.is_dir() and not root.is_symlink(), 'history', 'invalid history directory')
    for path in root.iterdir():
        match = NAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_dir() or not (path / ENTRY).is_file():
            continue
        marker_bytes += (path / ENTRY).stat().st_size
        core.require(len(result) < 10000 and marker_bytes <= 16 * 1024 * 1024,
                     'limit', 'history metadata budget exceeded')
        record = read_json(path / ENTRY)
        core.require(isinstance(record, dict) and type(record.get('history_schema')) is int and record['history_schema'] == 1 and
                     type(record.get('sequence')) is int and record['sequence'] == int(match[1]),
                     'history', 'invalid entry marker')
        core.require(set(record) == {'history_schema', 'sequence', 'status', 'counts', 'files'} and
                     record['status'] in ('complete', 'complete-with-warnings'), 'history', 'unknown entry fields')
        core.validate_counts(record['counts'])
        files = record.get('files')
        validate_payloads(files)
        if verify:
            core.require({p.name for p in path.iterdir()} == set(files) | {ENTRY},
                         'history', 'entry contains additional files; preserved')
            for name, expected in files.items():
                core.verify_file(path / name, expected)
        result.append(dict(name=path.name, integrity='verified' if verify else 'unchecked', **record))
    return sorted(result, key=lambda row: row['sequence'])


def add_history(source, destination):
    source = pathlib.Path(source)
    summary = core.inspect_report(source)
    with locked(destination) as root:
        current = entries(root)
        state = read_json(root / STATE) if (root / STATE).exists() else None
        if state is None:
            core.require(not current, 'history', 'history state is missing; entries preserved')
            previous = 0
        else:
            core.require(isinstance(state, dict) and type(state.get('history_schema')) is int and state['history_schema'] == 1 and
                         core.integer(state.get('last_sequence'), 99999999), 'history', 'invalid history state')
            previous = max(state['last_sequence'], max((r['sequence'] for r in current), default=0))
        sequence = previous + 1
        while (root / f'report-{sequence:08d}').exists() or (root / f'report-{sequence:08d}').is_symlink():
            sequence += 1
        core.require(sequence <= 99999999, 'limit', 'history sequence exhausted')
        # Reserve the number first. An interruption can create a gap, never a
        # reused identity or an overwritten earlier generation.
        write_state(root, dict(history_schema=1, last_sequence=sequence))
        with tempfile.TemporaryDirectory(prefix='.pending-history-', dir=root) as temporary:
            staged = pathlib.Path(temporary) / 'generation'
            staged.mkdir(mode=0o700)
            names = sorted(core.FILES | {'manifest.json'}) if source.is_dir() else ['declarations.jsonl']
            files = {}
            total = 0
            for name in names:
                origin = source / name if source.is_dir() else source
                digest = hashlib.sha256()
                size = 0
                with core.checked_file(origin, core.MAX_BYTES) as incoming, (staged / name).open('wb') as output:
                    while block := incoming.read(1024 * 1024):
                        total += len(block)
                        core.require(total <= core.MAX_BYTES + 65536, 'limit', 'history payload budget')
                        size += len(block)
                        digest.update(block)
                        output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                files[name] = dict(bytes=size, sha256=digest.hexdigest())
            copied = core.inspect_report(staged if source.is_dir() else staged / 'declarations.jsonl')
            core.require(copied['sha256'] == summary['sha256'], 'integrity', 'source changed during history copy')
            record = dict(history_schema=1, sequence=sequence, status=summary['status'],
                          counts=summary['counts'], files=files)
            marker = (encode(record) + '\n').encode('utf-8')
            core.require(len(marker) <= 65536, 'limit', 'history entry marker budget')
            with (staged / ENTRY).open('wb') as file:
                file.write(marker)
                file.flush()
                os.fsync(file.fileno())
            name = f'report-{sequence:08d}'
            core.require(not (root / name).exists(), 'history', 'generation appeared during publication')
            staged.rename(root / name)
        return dict(name=name, **record)


def prune_history(root, keep, *, dry_run=False):
    core.require(core.integer(keep, 100000), 'option', 'history retention count')
    with locked(root) as root:
        records = entries(root, verify=True)
        planned = records[:max(0, len(records)-keep)]
        removed, failures, publication_failures = [], [], []
        if not dry_run:
            for record in planned:
                path = root / record['name']
                # Retire the generation atomically before any content is removed.
                # Cleanup failures cannot leave a listed, apparently complete run.
                retired = root / ('.retired-' + record['name'] + '-' + secrets.token_hex(8))
                try:
                    for name, expected in record['files'].items():
                        core.verify_file(path / name, expected)
                    path.rename(retired)
                except (OSError, core.ReportError) as error:
                    publication_failures.append(dict(path=path.name, reason=str(error)))
                    continue
                removed.append(record['name'])
                try:
                    finish_retirement(retired, record)
                except (OSError, core.ReportError) as error:
                    failures.append(dict(path=retired.name, reason=str(error)))
        status = 'partial' if publication_failures else 'complete-with-warnings' if failures else 'complete'
        return dict(status='preview' if dry_run else status, dry_run=dry_run, keep=keep, planned=[r['name'] for r in planned], removed=removed,
                    retained=len(records)-len(removed), cleanup_failures=failures, publication_failures=publication_failures)


def finish_retirement(path, record):
    core.require(not path.is_symlink() and {p.name for p in path.iterdir()} <= set(record['files']) | {ENTRY},
                 'history', 'retired entry contains unrelated files; preserved')
    for name, expected in record['files'].items():
        if (path / name).exists() or (path / name).is_symlink():
            core.verify_file(path / name, expected)
    for name in record['files']:
        (path / name).unlink(missing_ok=True)
    (path / ENTRY).unlink()
    path.rmdir()


def cleanup_history(root):
    cleaned, failures = [], []
    with locked(root) as root:
        for path in root.iterdir():
            if not re.fullmatch(r'\.retired-report-[0-9]{8}-[0-9a-f]{16}', path.name) or path.is_symlink() or not path.is_dir():
                continue
            try:
                record = read_json(path / ENTRY)
                core.require(isinstance(record, dict) and type(record.get('history_schema')) is int and
                             record['history_schema'] == 1, 'history', 'retired marker')
                validate_payloads(record.get('files'))
                finish_retirement(path, record)
                cleaned.append(path.name)
            except (OSError, core.ReportError) as error:
                failures.append(dict(path=path.name, reason=str(error)))
    return dict(status='partial' if failures else 'complete', cleaned=cleaned, cleanup_failures=failures)
