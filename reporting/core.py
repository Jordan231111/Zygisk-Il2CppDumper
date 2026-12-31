"""Validate and index an immutable report without retaining the full dataset."""
import collections
import hashlib
import json
import math
import os
import pathlib
import re
import sqlite3
import stat
import tempfile

SCHEMA = 1
INDEX_SCHEMA = 1
INDEX_APPLICATION = 0x49324344
MAX_LINE = 32 * 1024 * 1024
MAX_BYTES = 1024 * 1024 * 1024
KINDS = {'assembly', 'type', 'field', 'property', 'method', 'event', 'module', 'evidence'}
FILES = {'dump.cs', 'declarations.jsonl', 'diagnostics.json'}
COUNTS = {'classes': 'type', 'fields': 'field', 'properties': 'property', 'methods': 'method'}
WIDTHS = {'System.SByte': 1, 'System.Byte': 1, 'System.Int16': 2, 'System.UInt16': 2,
          'System.Int32': 4, 'System.UInt32': 4, 'System.Int64': 8, 'System.UInt64': 8,
          'System.Char': 2, 'System.Boolean': 1, 'System.Single': 4, 'System.Double': 8}


class ReportError(ValueError):
    def __init__(self, stage, detail):
        self.stage = stage
        super().__init__(f'{stage}: {detail}')


def require(test, stage, detail):
    if not test:
        raise ReportError(stage, detail)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'json', f'duplicate key {key!r}')
        result[key] = value
    return result


def finite_number(value):
    result = float(value)
    require(math.isfinite(result), 'json', 'nonfinite number')
    return result


def reject_constant(value):
    raise ReportError('json', f'unsupported number {value}')


def parse_json(raw):
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object,
                           parse_constant=reject_constant, parse_float=finite_number)
        json.dumps(value, ensure_ascii=False).encode('utf-8')
        return value
    except ReportError:
        raise
    except (UnicodeError, ValueError, RecursionError) as error:
        raise ReportError('json', str(error)) from error


def integer(value, maximum=MAX_BYTES):
    return type(value) is int and 0 <= value <= maximum


def validate_counts(value):
    require(isinstance(value, dict) and all(isinstance(k, str) and len(k) <= 64 and integer(v)
            for k, v in value.items()), 'counts', 'nonnegative integer counters required')


def checked_file(path, limit):
    require(not path.is_symlink(), 'path', f'linked input {path.name}')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(path, flags)
    except OSError as error:
        raise ReportError('input', f'{path.name}: {error.strerror}') from error
    try:
        status = os.fstat(fd)
        require(stat.S_ISREG(status.st_mode), 'path', f'not a regular file {path.name}')
        require(status.st_size <= limit, 'limit', f'oversized {path.name}')
        return os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise


def load_manifest(source):
    require(not source.resolve().name.startswith('.pending-'), 'completion', 'pending generation')
    path = source / 'manifest.json'
    with checked_file(path, 65536) as file:
        manifest = parse_json(file.read(65537))
    require(isinstance(manifest, dict) and type(manifest.get('schema')) is int and manifest['schema'] == SCHEMA, 'schema', 'manifest version')
    require(manifest.get('status') in ('complete', 'complete-with-warnings'), 'completion', 'unpublished generation')
    files = manifest.get('files')
    require(isinstance(files, dict) and set(files) == FILES, 'manifest', 'unexpected output files')
    require(isinstance(manifest.get('counts'), dict), 'manifest', 'missing counts')
    validate_counts(manifest['counts'])
    require(integer(manifest.get('records')) and manifest['records'] >= 2, 'manifest', 'line count')
    for name, item in files.items():
        require(isinstance(item, dict) and integer(item.get('bytes')), 'manifest', f'{name} size')
        require(isinstance(item.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', item['sha256']),
                'manifest', f'{name} digest')
    require(sum(x['bytes'] for x in files.values()) <= MAX_BYTES, 'limit', 'bundle byte budget')
    return manifest


def verify_file(path, expected):
    digest = hashlib.sha256()
    size = 0
    with checked_file(path, MAX_BYTES) as file:
        while block := file.read(1024 * 1024):
            size += len(block)
            require(size <= MAX_BYTES, 'limit', f'oversized {path.name}')
            digest.update(block)
    require(size == expected['bytes'] and digest.hexdigest() == expected['sha256'], 'integrity', path.name)


def identity(*parts):
    digest = hashlib.sha256()
    for part in parts:
        data = part.encode('utf-8')
        digest.update(str(len(data)).encode('ascii') + b':' + data)
    return digest.hexdigest()


def record_key(record):
    if record['kind'] == 'assembly':
        return identity('', 'assembly', record['name'])
    if record['kind'] == 'type':
        return identity(record['owner_key'], 'type', record.get('raw_name', ''),
                        record.get('namespace', ''), record.get('declaring_type', ''),
                        *record.get('declaring_names', []))
    values = [record['owner_key'], record['kind'], record['name']]
    for parameter in record.get('parameters', []):
        values += [parameter['type'], 'unknown' if parameter.get('byref') is None
                   else 'ref' if parameter['byref'] else 'value']
    return identity(*values)


def validate_record(record):
    require(isinstance(record, dict), 'record', 'object required')
    kind = record.get('kind')
    require(isinstance(kind, str) and kind in KINDS, 'schema', 'unsupported record kind')
    for key in ('id', 'key', 'owner', 'owner_key', 'name', 'type', 'csharp'):
        require(isinstance(record.get(key), str), 'record', f'{kind} missing {key}')
    require(0 < len(record['id']) <= 512 and '\0' not in record['id'], 'identity', 'invalid record id')
    require(len(record['owner']) <= 512, 'identity', 'oversized owner id')
    require(record['owner_key'] == '' or re.fullmatch('[0-9a-f]{64}', record['owner_key']),
            'identity', 'invalid owner key')
    for key in ('namespace', 'raw_name', 'declaring_type', 'category', 'reason'):
        require(isinstance(record.get(key, ''), str), 'record', key)
    for key in ('parent_type', 'enum_storage'):
        require(isinstance(record.get(key, ''), str), 'record', key)
    require(record.get('byref') is None or type(record['byref']) is bool, 'record', 'byref')
    interfaces = record.get('interfaces', [])
    require(isinstance(interfaces, list) and len(interfaces) <= 65536 and
            all(isinstance(name, str) for name in interfaces), 'record', 'interfaces')
    require(re.fullmatch('[0-9a-f]{64}', record['key']), 'identity', 'invalid semantic key')
    flags = record.get('flags')
    require(flags is None or integer(flags, 0xffffffff), 'record', 'flags')
    for key in ('token', 'getter_flags', 'setter_flags', 'implementation_flags', 'declaration_flags'):
        require(record.get(key) is None or integer(record[key], 0xffffffff), 'record', key)
    for key, allowed in (('name_state', ('available', 'missing', 'unreadable')),
                         ('type_state', ('available', 'unavailable', 'not-applicable'))):
        require(key not in record or record[key] in allowed, 'record', key)
    for key in ('va', 'rva', 'offset', 'file_offset', 'load_bias'):
        value = record.get(key)
        require(value is None or isinstance(value, str) and
                re.fullmatch('0x[0-9a-f]{1,16}', value), 'record', key)
    declaring = record.get('declaring_names', [])
    require(isinstance(declaring, list) and len(declaring) <= 32 and
            all(isinstance(name, str) for name in declaring), 'relations', 'declaring name segments')
    require(isinstance(record.get('module', ''), str) and len(record.get('module', '')) <= 512,
            'relations', 'module reference')
    if kind == 'module':
        require(integer(record.get('machine'), 65535), 'module', 'ELF machine')
        segments = record.get('segments')
        require(isinstance(segments, list) and len(segments) <= 4096, 'module', 'program headers')
        for segment in segments:
            require(isinstance(segment, dict) and integer(segment.get('kind'), 0xffffffff) and
                    integer(segment.get('flags'), 0xffffffff), 'module', 'segment flags')
            for key in ('offset', 'vaddr', 'file_size', 'memory_size'):
                require(isinstance(segment.get(key), str) and re.fullmatch('0x[0-9a-f]{1,16}', segment[key]),
                        'module', 'segment ' + key)
            require(int(segment['memory_size'], 16) >= int(segment['file_size'], 16), 'module', 'segment sizes')
            require(int(segment['vaddr'], 16) + int(segment['memory_size'], 16) <= 2**64 - 1 and
                    int(segment['offset'], 16) + int(segment['file_size'], 16) <= 2**64 - 1,
                    'module', 'segment overflow')
    parameters = record.get('parameters', [])
    require(isinstance(parameters, list) and len(parameters) <= 4096, 'limit', 'parameter list')
    for param in parameters:
        require(isinstance(param, dict) and isinstance(param.get('name'), str) and
                isinstance(param.get('type'), str), 'parameter', 'name/type')
        require(param.get('byref') is None or type(param['byref']) is bool, 'parameter', 'byref')
        require(param.get('flags') is None or integer(param['flags'], 0xffffffff), 'parameter', 'flags')
        require('default_state' not in param or param['default_state'] in
                ('unknown', 'unavailable', 'not-applicable', 'redacted'), 'parameter', 'default state')
        for key, allowed in (('name_state', ('available', 'missing', 'unreadable')),
                             ('type_state', ('available', 'unavailable', 'not-applicable'))):
            require(key not in param or param[key] in allowed, 'parameter', key)
    count = record.get('parameter_count')
    require(count is None or integer(count, 4096), 'record', 'parameter count')
    if kind == 'method' or kind == 'property' and (count is not None or not record.get('reason')):
        require(count == len(parameters), 'counts', 'parameter count mismatch')
    value = record.get('value', {})
    require(isinstance(value, dict) and isinstance(value.get('state'), str), 'value', 'state')
    for key in ('type', 'literal', 'data', 'encoding'):
        require(isinstance(value.get(key, ''), str), 'value', key)
    require(value['state'] in ('not-applicable', 'available', 'null', 'unavailable', 'unsupported', 'redacted'),
            'value', 'unsupported value state')
    if value.get('state') == 'available':
        data = value.get('data')
        require(isinstance(data, str) and len(data) <= 65536 * 4 and
                re.fullmatch('(?:[0-9a-f]{2})*', data), 'value', 'byte representation')
        if value.get('encoding') == 'utf16le':
            require(value.get('type') == 'System.String' and len(data) % 4 == 0, 'value', 'UTF-16 units')
        else:
            require(value.get('encoding') == 'little-endian' and value.get('type') in WIDTHS and
                    len(data) == WIDTHS[value['type']] * 2, 'value', 'scalar width')
    if value.get('state') == 'null':
        require(value.get('type') == 'System.String', 'value', 'null literal type')
    require(record_key(record) == record['key'], 'identity', 'semantic key mismatch')


def create_database(connection):
    connection.execute(f'PRAGMA application_id={INDEX_APPLICATION}')
    connection.execute(f'PRAGMA user_version={INDEX_SCHEMA}')
    connection.executescript("""
        PRAGMA foreign_keys=ON;
        PRAGMA cache_size=-8192;
        PRAGMA temp_store=FILE;
        CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE records(
            ordinal INTEGER PRIMARY KEY,
            id TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            owner TEXT REFERENCES records(id) DEFERRABLE INITIALLY DEFERRED,
            semantic_key TEXT NOT NULL,
            owner_key TEXT NOT NULL,
            name TEXT NOT NULL,
            namespace TEXT NOT NULL,
            flags INTEGER,
            data TEXT NOT NULL);
        CREATE INDEX record_keys ON records(semantic_key);
        CREATE INDEX record_owners ON records(owner,kind);
        CREATE INDEX record_names ON records(name);
        CREATE TABLE links(source TEXT REFERENCES records(id) DEFERRABLE INITIALLY DEFERRED,
            target TEXT REFERENCES records(id) DEFERRABLE INITIALLY DEFERRED, role TEXT);
    """)


def validate_addresses(connection, pointer_bits):
    modules = collections.OrderedDict()
    for identity, module_id, raw in connection.execute('''SELECT r.id,l.target,r.data FROM links l
            JOIN records r ON r.id=l.source WHERE l.role='module' AND r.kind='method' '''):
        if module_id not in modules:
            module = json.loads(connection.execute('SELECT data FROM records WHERE id=?', (module_id,)).fetchone()[0])
            modules[module_id] = {key: module.get(key) for key in ('load_bias', 'machine', 'segments')}
            if len(modules) > 16:
                modules.popitem(last=False)
        module = modules[module_id]
        modules.move_to_end(module_id)
        record = json.loads(raw)
        va, rva, offset, bias = (int(value, 16) if value is not None else None for value in
                                (record.get('va'), record.get('rva'), record.get('file_offset'), module.get('load_bias')))
        for address in (va, rva, bias):
            require(address is None or address < 2**pointer_bits, 'address', f'pointer width for {identity}')
        if va is not None and rva is not None and bias is not None:
            require(va == rva + bias, 'address', f'load bias for {identity}')
        if offset is not None:
            require(rva is not None, 'address', f'file offset without RVA for {identity}')
            position = rva & ~1 if record.get('isa') == 'thumb' else rva
            matches = [segment for segment in module['segments'] if segment['kind'] == 1 and segment['flags'] & 1 and
                       int(segment['vaddr'], 16) <= position < int(segment['vaddr'], 16) + int(segment['file_size'], 16)]
            require(any(offset == int(segment['offset'], 16) + position - int(segment['vaddr'], 16)
                        for segment in matches), 'address', f'file offset for {identity}')


def _consume(source, connection, manifest):
    path = source / 'declarations.jsonl' if source.is_dir() else source
    seen = collections.Counter()
    checksum = hashlib.sha256()
    line_count = byte_count = 0
    header = end = None
    with checked_file(path, MAX_BYTES) as file:
        while True:
            raw = file.readline(MAX_LINE + 1)
            if not raw:
                break
            line_count += 1
            byte_count += len(raw)
            require(len(raw) <= MAX_LINE and byte_count <= MAX_BYTES, 'limit', 'record or input byte budget')
            require(raw.endswith(b'\n') and raw.strip(), 'json', f'line {line_count} must be nonempty and LF-terminated')
            checksum.update(raw)
            record = parse_json(raw)
            require(isinstance(record, dict), 'record', f'line {line_count}')
            kind = record.get('kind')
            if header is None:
                require(kind == 'report' and type(record.get('schema')) is int and record['schema'] == SCHEMA, 'schema', 'report header')
                require(type(record.get('pointer_bits')) is int and record['pointer_bits'] in (32, 64), 'schema', 'pointer width')
                require(record.get('name_encoding') == 'byte-escaped-v1', 'schema', 'name encoding')
                header = record
                continue
            require(end is None, 'completion', 'records after end marker')
            if kind == 'end':
                end = record
                require(record.get('status') in ('complete', 'complete-with-warnings'), 'completion', 'end status')
                continue
            require(kind != 'report', 'schema', 'repeated header')
            validate_record(record)
            connection.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?)',
                               (line_count, record['id'], kind, record['owner'] or None,
                                record['key'], record['owner_key'], record['name'],
                                record.get('namespace', ''), record.get('flags'),
                                json.dumps(record, ensure_ascii=False, separators=(',', ':'))))
            seen[kind] += 1
            if record.get('module'):
                connection.execute('INSERT INTO links VALUES(?,?,?)', (record['id'], record['module'], 'module'))
    require(header is not None and end is not None and isinstance(end.get('counts'), dict),
            'completion', 'missing end marker or counts')
    validate_counts(end['counts'])
    for key, kind in COUNTS.items():
        require(integer(end['counts'].get(key)) and end['counts'][key] == seen[kind],
                'counts', f'{key} mismatch')
    foreign = connection.execute('PRAGMA foreign_key_check').fetchone()
    require(foreign is None, 'relations', 'unresolved owner')
    wrong = connection.execute("""SELECT c.id FROM records c JOIN records p ON c.owner=p.id
                                  WHERE c.owner_key != p.semantic_key LIMIT 1""").fetchone()
    require(wrong is None, 'relations', 'owner semantic key mismatch')
    invalid_owner = connection.execute("""
        SELECT c.id FROM records c LEFT JOIN records p ON c.owner=p.id
        WHERE (c.kind='type' AND (p.kind IS NULL OR p.kind!='assembly'))
           OR (c.kind IN ('field','property','method','event') AND
               (p.kind IS NULL OR p.kind!='type'))
           OR (c.kind IN ('assembly','module','evidence') AND c.owner IS NOT NULL) LIMIT 1
    """).fetchone()
    require(invalid_owner is None, 'relations', 'invalid owner kind')
    wrong_module = connection.execute("""SELECT l.source FROM links l JOIN records r ON r.id=l.target
        WHERE l.role='module' AND r.kind!='module' LIMIT 1""").fetchone()
    require(wrong_module is None, 'relations', 'invalid native module kind')
    validate_addresses(connection, header['pointer_bits'])
    if manifest is not None:
        expected = manifest['files']['declarations.jsonl']
        require(byte_count == expected['bytes'] and checksum.hexdigest() == expected['sha256'],
                'integrity', 'declarations.jsonl')
        require(line_count == manifest.get('records') and end['counts'] == manifest['counts'],
                'counts', 'manifest mismatch')
        require(end['status'] == manifest['status'], 'completion', 'manifest status mismatch')
    duplicates = connection.execute("""SELECT count(*) FROM
                      (SELECT semantic_key FROM records GROUP BY semantic_key HAVING count(*)>1)""").fetchone()[0]
    result = dict(schema=SCHEMA, header=header, counts=end['counts'], records=dict(seen),
                  status=end['status'], bytes=byte_count, sha256=checksum.hexdigest(),
                  duplicate_keys=duplicates, integrity='verified' if manifest else 'computed')
    connection.execute('INSERT INTO metadata VALUES(?,?)', ('summary', json.dumps(result)))
    if manifest:
        connection.execute('INSERT INTO metadata VALUES(?,?)', ('manifest', json.dumps(manifest)))
    return result


def import_report(source, destination):
    source = pathlib.Path(source)
    destination = pathlib.Path(destination)
    require(not source.is_symlink(), 'path', 'linked report root')
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(source) if source.is_dir() else None
    if manifest:
        for name in ('dump.cs', 'diagnostics.json'):
            verify_file(source / name, manifest['files'][name])
        with checked_file(source / 'diagnostics.json', 65536) as file:
            diag = parse_json(file.read(65537))
        require(isinstance(diag, dict) and type(diag.get('schema')) is int and
                diag['schema'] == SCHEMA and diag.get('counts') == manifest['counts'],
                'counts', 'diagnostic summary mismatch')
        validate_counts(diag['counts'])
    with tempfile.TemporaryDirectory(prefix='.report-index-', dir=destination.parent) as temp:
        output = pathlib.Path(temp) / 'index.sqlite'
        connection = sqlite3.connect(output)
        try:
            create_database(connection)
            connection.execute('BEGIN')
            result = _consume(source, connection, manifest)
            connection.commit()
            require(connection.execute('PRAGMA integrity_check').fetchone() == ('ok',), 'index', 'database integrity')
        except sqlite3.Error as error:
            raise ReportError('index', str(error)) from error
        finally:
            connection.close()
        with output.open('r+b') as file:
            os.fsync(file.fileno())
        output.chmod(0o600)
        require(not destination.is_symlink(), 'path', 'linked destination')
        output.replace(destination)
    return result


def inspect_report(source):
    with tempfile.TemporaryDirectory(prefix='report-inspect-') as temp:
        return import_report(source, pathlib.Path(temp) / 'index.sqlite')
