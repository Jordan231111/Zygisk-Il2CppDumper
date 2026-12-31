"""Deterministic offline renderers; publish a fresh directory only after success."""
import concurrent.futures
import csv
import hashlib
import html
import json
import os
import pathlib
import sqlite3
import tempfile
import threading

from . import core
from .query import Report, Selection, encode


class Budget:
    def __init__(self, limit):
        self.limit, self.used = limit, 0
        self.lock = threading.Lock()

    def consume(self, size):
        with self.lock:
            core.require(size <= self.limit - self.used, 'limit', 'export byte budget')
            self.used += size

    def open(self, path, newline='\n'):
        return BoundedFile(path, self, newline)


class BoundedFile:
    def __init__(self, path, budget, newline):
        self.stream = pathlib.Path(path).open('w', encoding='utf-8', newline=newline)
        self.budget = budget

    def write(self, text):
        self.budget.consume(len(text.encode('utf-8')))
        return self.stream.write(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def close(self):
        self.stream.close()

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()


def output_paths(root):
    # Stream even a namespace containing hundreds of thousands of files.
    # SQLite performs deterministic ordering on disk below.
    with os.scandir(root) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                yield from output_paths(entry.path)
            elif entry.is_file(follow_symlinks=False):
                yield pathlib.Path(entry.path)


def counts(records):
    return {name: records.get(kind, 0) for name, kind in core.COUNTS.items()}


def redacted_selection(selection):
    result = {key: selection[key] for key in ('selected', 'excluded', 'context', 'scope') if key in selection}
    result['criteria'] = {key: 'redacted' for key in selection.get('criteria', {})
                          if key in Selection.__dataclass_fields__}
    result['records'] = {key: value for key, value in selection.get('records', {}).items() if key in core.KINDS}
    return result


def declaration_lines(typ, members):
    # This is a declaration report. The stored fragments preserve unresolved
    # names and unavailable information rather than inventing compilable code.
    header = typ.get('csharp', '')
    for line in header.splitlines(keepends=True):
        if not line.startswith('// Type ID:'):
            yield line
    yield '\n{\n'
    for member in members:
        yield member.get('csharp', '')
    yield '}\n'


def _write_type(arguments):
    database, identity, path, budget = arguments
    connection = sqlite3.connect(pathlib.Path(database).as_uri() + '?mode=ro', uri=True)
    try:
        typ = json.loads(connection.execute('SELECT data FROM records WHERE id=?', (identity,)).fetchone()[0])
        rows = connection.execute('''SELECT r.data FROM records r JOIN export_selection s USING(id)
            JOIN normalized n USING(id) WHERE r.owner=? ORDER BY r.kind,n.stable_id''', (identity,))
        with budget.open(path) as stream:
            stream.writelines(declaration_lines(typ, (json.loads(row[0]) for row in rows)))
    finally:
        connection.close()


def _parallel_types(report, root, workers, budget):
    # A bounded queue avoids one Future (and path) per type in a large report.
    report.db.execute('CREATE TABLE export_selection AS SELECT * FROM selected')
    report.db.commit()
    pending = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        try:
            for typ in report.records(kind='type'):
                assembly = report.stable(typ['owner'])
                namespace = core.identity(typ.get('namespace', ''))
                relative = pathlib.Path('a-' + assembly[:20]) / ('n-' + namespace[:20]) / (report.stable(typ['id']) + '.cs')
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                pending.add(pool.submit(_write_type, (str(report.path), typ['id'], str(path), budget)))
                if len(pending) >= workers * 2:
                    finished, pending = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
                    for future in finished:
                        future.result()
                yield str(relative), typ
            for future in concurrent.futures.as_completed(pending):
                future.result()
        except BaseException:
            for future in pending:
                future.cancel()
            raise


def _type_output(report, root, split, workers, budget):
    with budget.open(root / 'paths.jsonl') as mapping:
        if split == 'type':
            for path, typ in _parallel_types(report, root, workers, budget):
                mapping.write(encode(dict(path=path, id=typ['id'], key=typ['key'], name=typ['name'],
                                          assembly=typ['owner'], namespace=typ.get('namespace', ''))) + '\n')
            return
        # Group ordering is performed by SQLite. Keep one file open at a time.
        group_sql = "a.stable_id" if split == 'assembly' else "a.stable_id || ':' || t.namespace"
        if split is None:
            group_sql = "'all'"
        rows = report.db.execute(f'''SELECT t.id,{group_sql} AS grouping FROM records t
                JOIN selected s ON s.id=t.id JOIN normalized n ON n.id=t.id
                JOIN normalized a ON a.id=t.owner WHERE t.kind='type'
                ORDER BY grouping,n.stable_id''')
        stream, previous = None, None
        try:
            for identity, group in rows:
                if group != previous:
                    if stream:
                        stream.close()
                    name = 'dump.cs' if split is None else core.identity(group) + '.cs'
                    stream = budget.open(root / name)
                    previous = group
                typ = report.record(identity)
                stream.writelines(declaration_lines(typ, report.type_members(identity)))
                mapping.write(encode(dict(path=name, id=identity, key=typ['key'], name=typ['name'],
                                          assembly=typ['owner'], namespace=typ.get('namespace', ''))) + '\n')
        finally:
            if stream:
                stream.close()


def _jsonl(report, root, selection, profile, budget):
    header = dict(kind='report', schema=1, name_encoding='byte-escaped-v1',
                  pointer_bits=report.summary['header']['pointer_bits'],
                  contract='derived-declarations/1', profile=profile,
                  selection={key: value for key, value in selection.items() if key != 'history'},
                  selection_history=selection['history'])
    with budget.open(root / 'declarations.jsonl') as stream:
        stream.write(encode(header) + '\n')
        for record in report.records(canonical=profile in ('diff', 'redacted')):
            # The source schema requires the presentation key, even when a
            # normalized or redacted view intentionally has no presentation.
            record.setdefault('csharp', '')
            stream.write(encode(record) + '\n')
        stream.write(encode(dict(kind='end', status=report.summary['status'],
                                 counts=counts(selection['records']))) + '\n')


def _delimited(report, root, delimiter, budget):
    name = 'summary.tsv' if delimiter == '\t' else 'summary.csv'
    with budget.open(root / name, newline='') as stream:
        writer = csv.writer(stream, delimiter=delimiter, lineterminator='\n')
        writer.writerow(['id', 'kind', 'name', 'owner', 'type', 'flags', 'reason'])
        for record in report.records(canonical=True):
            writer.writerow([record.get(k, '') for k in ('id', 'kind', 'name', 'owner', 'type', 'flags', 'reason')])


def _html(report, root, budget):
    page_size = 100
    total = report.db.execute('SELECT count(*) FROM selected').fetchone()[0]
    pages = max(1, (total + page_size - 1) // page_size)
    records = iter(report.records())
    for page in range(pages):
        name = 'index.html' if page == 0 else f'page-{page}.html'
        with budget.open(root / name) as stream:
            stream.write('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
                         '<title>Declaration report</title><style>body{font:16px system-ui;margin:2rem;max-width:90rem}'
                         'pre{white-space:pre-wrap;overflow-wrap:anywhere}article{border-top:1px solid #888;padding:1rem 0}'
                         '</style><h1>Declaration report</h1>')
            stream.write(f'<p>Page {page+1} of {pages}. {total} selected records. '
                         'Browse these pages offline, or use the CLI query command to search the full report.</p><nav>')
            if page:
                previous = 'index.html' if page == 1 else f'page-{page-1}.html'
                stream.write(f'<a href="{previous}">Previous</a> ')
            if page + 1 < pages:
                stream.write(f'<a href="page-{page+1}.html">Next</a>')
            stream.write('</nav>')
            for unused in range(page_size):
                record = next(records, None)
                if record is None:
                    break
                stream.write('<article><h2>' + html.escape(record['kind'] + ': ' + record['name']) + '</h2><pre>' +
                             html.escape(record.get('csharp') or encode(record)) + '</pre></article>')


def export_report(source, destination, *, format='jsonl', profile='structured', selection=Selection(),
                  split=None, workers=1, addresses=False, byte_limit=4 * core.MAX_BYTES):
    core.require(format in ('jsonl', 'csharp', 'csv', 'tsv', 'html', 'diagnostics'), 'option', 'output format')
    core.require(profile in ('structured', 'legacy', 'readable', 'diff', 'redacted', 'diagnostics'), 'option', 'profile')
    core.require(type(workers) is int and 1 <= workers <= 8, 'option', 'workers must be 1..8')
    core.require(split in (None, 'type', 'assembly', 'namespace'), 'option', 'split mode')
    core.require(split is None or format == 'csharp', 'option', 'split requires C# output')
    core.require(profile != 'redacted' or format == 'jsonl', 'option', 'redaction requires JSON Lines')
    core.require(profile != 'diff' or format == 'jsonl', 'option', 'diff profile requires JSON Lines')
    core.require(profile != 'diagnostics' or format == 'diagnostics', 'option', 'diagnostics profile requires diagnostics format')
    core.require(core.integer(byte_limit, 4 * core.MAX_BYTES), 'option', 'export byte limit')
    budget = Budget(byte_limit)
    destination = pathlib.Path(destination)
    core.require(not destination.exists() and not destination.is_symlink(), 'output', 'destination already exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Report(source, addresses=addresses, redacted=profile == 'redacted') as report:
        selected = report.select(selection)
        if profile == 'redacted':
            history = [redacted_selection(item) for item in selected['history']]
            selected = redacted_selection(selected)
            selected['history'] = history
        with tempfile.TemporaryDirectory(prefix='.report-export-', dir=destination.parent) as temporary:
            root = pathlib.Path(temporary) / 'generation'
            root.mkdir(mode=0o700)
            if profile == 'legacy':
                core.require(format == 'csharp' and not selection.criteria() and split is None,
                             'option', 'legacy requires unfiltered flat C#')
                core.require(pathlib.Path(source).is_dir(), 'input', 'legacy requires an original bundle')
                expected = core.load_manifest(pathlib.Path(source))['files']['dump.cs']
                with core.checked_file(pathlib.Path(source) / 'dump.cs', core.MAX_BYTES) as src, (root / 'dump.cs').open('wb') as dst:
                    while block := src.read(1024 * 1024):
                        budget.consume(len(block))
                        dst.write(block)
                core.verify_file(root / 'dump.cs', expected)
            elif format == 'jsonl':
                _jsonl(report, root, selected, profile, budget)
            elif format == 'csharp':
                _type_output(report, root, split, workers, budget)
            elif format in ('csv', 'tsv'):
                _delimited(report, root, '\t' if format == 'tsv' else ',', budget)
            elif format == 'html':
                _html(report, root, budget)
            # A disk-backed manifest avoids retaining every split filename.
            file_count = byte_count = 0
            report.db.execute('CREATE TEMP TABLE output_files(path TEXT PRIMARY KEY)')
            report.db.executemany('INSERT INTO output_files VALUES(?)',
                                  ((path.relative_to(root).as_posix(),) for path in output_paths(root)))
            with budget.open(root / 'files.jsonl') as files:
                for name, in report.db.execute('SELECT path FROM output_files ORDER BY path'):
                    path = root / name
                    with path.open('rb') as file:
                        digest = hashlib.file_digest(file, 'sha256').hexdigest()
                    size = path.stat().st_size
                    byte_count += size
                    file_count += 1
                    files.write(encode(dict(path=name, bytes=size, sha256=digest)) + '\n')
            summary = dict(export_schema=1, status=report.summary['status'], format=format, profile=profile,
                           selection=selected, counts=counts(selected['records']), files=file_count,
                           bytes=byte_count, source_counts=report.summary['counts'],
                           source_sha256=report.summary['sha256'], source_integrity=report.summary['integrity'],
                           limitations=['declaration report; method bodies are not recovered'])
            if profile == 'redacted':
                summary.pop('source_sha256')
                summary['source_counts'] = {key: value for key, value in summary['source_counts'].items() if key in core.COUNTS}
                summary['redacted'] = ['native locations', 'constant values', 'presentation', 'source paths',
                                       'diagnostic details', 'unknown extensions']
            with (root / 'files.jsonl').open('rb') as stream:
                summary['files_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
            with budget.open(root / 'export.json') as stream:
                stream.write(encode(summary) + '\n')
            # Refuse an existing generation, including empty directories.
            core.require(not destination.exists() and not destination.is_symlink(), 'output', 'destination appeared')
            root.rename(destination)
    return summary
