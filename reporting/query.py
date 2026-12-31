"""Bounded, disk-backed queries and stable identities for declaration reports."""
import dataclasses
import hashlib
import json
import os
import pathlib
import sqlite3
import tempfile

from . import core


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def redact_record(record):
    allowed = {'kind', 'id', 'owner', 'key', 'owner_key', 'name', 'type', 'category', 'namespace',
               'name_state', 'type_state', 'flags', 'implementation_flags', 'declaration_flags',
               'token', 'parameter_count', 'getter_flags', 'setter_flags', 'byref', 'declaring_type',
               'raw_name', 'declaring_names', 'parent_type', 'enum_storage', 'interfaces', 'module',
               'isa', 'machine'}
    result = {key: value for key, value in record.items() if key in allowed}
    result['parameters'] = [{key: value for key, value in parameter.items() if key in
                            {'name', 'type', 'name_state', 'type_state', 'flags', 'byref', 'default_state'}}
                            for parameter in record.get('parameters', [])]
    for parameter in result['parameters']:
        if parameter.get('default_state') in ('available', 'null'):
            parameter['default_state'] = 'redacted'
    value = record.get('value', {})
    result['value'] = dict(state='redacted' if value.get('state') in ('available', 'null') else value.get('state'),
                          type=value.get('type', ''))
    if record.get('reason'):
        result['reason'] = 'details-redacted'
    if record['kind'] == 'module':
        result['segments'] = []
        result['segments_state'] = 'redacted'
    generic = record.get('generic')
    if isinstance(generic, dict):
        result['generic'] = {key: value for key, value in generic.items() if key in ('is_generic', 'is_inflated') and
                             (value is None or type(value) is bool)}
    return result


def normalize(record, addresses=False, redacted=False):
    """Keep declaration semantics, excluding presentation and acquisition order."""
    if redacted:
        record = redact_record(record)
    excluded = {'id', 'owner', 'csharp', 'index', 'source'}
    if not addresses:
        excluded |= {'va', 'rva', 'file_offset', 'load_bias', 'module_path'}
    result = {k: v for k, v in record.items() if k not in excluded}
    if isinstance(result.get('value'), dict):
        result['value'] = {k: v for k, v in result['value'].items() if k != 'literal'}
    return result


@dataclasses.dataclass(frozen=True)
class Selection:
    assembly: str | None = None
    namespace: str | None = None
    category: str | None = None
    visibility: str | None = None
    member: str | None = None
    warnings: bool | None = None
    search: str | None = None

    def criteria(self):
        return {k: v for k, v in dataclasses.asdict(self).items() if v is not None}


def visibility(record):
    flags = record.get('flags')
    if record['kind'] == 'property':
        flags = record.get('declaration_flags')
    if flags is None:
        return 'unknown'
    if record['kind'] == 'type':
        return ('internal', 'public', 'public', 'private', 'protected',
                'internal', 'private-protected', 'protected-internal')[flags & 7]
    return ('private-scope', 'private', 'private-protected', 'internal',
            'protected', 'protected-internal', 'public', 'unknown')[flags & 7]


def warned(record):
    return bool(record.get('reason') or record.get('name_state') in ('missing', 'unreadable') or
                record.get('type_state') == 'unavailable' or
                record.get('value', {}).get('state') in ('unavailable', 'unsupported'))


class Report:
    """An isolated validated index. Closing removes all temporary working data."""
    def __init__(self, source, *, addresses=False, redacted=False):
        core.require(type(addresses) is bool, 'option', 'address mode must be boolean')
        core.require(type(redacted) is bool and not (addresses and redacted), 'option', 'redaction excludes addresses')
        self.temp = tempfile.TemporaryDirectory(prefix='declaration-query-')
        self.path = pathlib.Path(self.temp.name) / 'index.sqlite'
        self.db = None
        try:
            source = pathlib.Path(source)
            cached = False
            if source.is_file():
                with core.checked_file(source, 8 * core.MAX_BYTES) as file:
                    cached = file.read(16) == b'SQLite format 3\0'
            if cached:
                self._copy_cache(source)
            else:
                self.summary = core.import_report(source, self.path)
                self.db = sqlite3.connect(self.path)
            self.db.execute('PRAGMA cache_size=-8192')
            self.db.execute('PRAGMA temp_store=FILE')
            self.db.execute('PRAGMA trusted_schema=OFF')
            self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * core.MAX_LINE + 8192)
            saved = self.db.execute("SELECT value FROM metadata WHERE key='normalization'").fetchone()
            mode = dict(version=1, addresses=addresses, redacted=redacted)
            if saved is None or core.parse_json(saved[0].encode()) != mode:
                self.db.execute('DROP TABLE IF EXISTS normalized')
                self._prepare(addresses, redacted)
                self.db.execute('INSERT OR REPLACE INTO metadata VALUES(?,?)', ('normalization', encode(mode)))
                self.db.commit()
        except BaseException:
            self.close()
            raise

    def _copy_cache(self, source):
        connection = sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)
        try:
            connection.execute('PRAGMA trusted_schema=OFF')
            connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * core.MAX_LINE + 8192)
            core.require(connection.execute('PRAGMA application_id').fetchone() == (core.INDEX_APPLICATION,) and
                         connection.execute('PRAGMA user_version').fetchone() == (core.INDEX_SCHEMA,),
                         'index', 'unsupported cache version; rebuild from the original report')
            schema = connection.execute("SELECT type,name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchall()
            core.require(all(kind in ('table', 'index') for kind, unused in schema), 'index', 'unsupported cache objects')
            tables = {name for kind, name in schema if kind == 'table'}
            core.require({'metadata', 'records', 'links'} <= tables <= {'metadata', 'records', 'links', 'normalized'},
                         'index', 'unexpected cache tables')
            core.require(connection.execute('PRAGMA quick_check').fetchone() == ('ok',), 'index', 'damaged cache')
            self.db = sqlite3.connect(self.path)
            connection.backup(self.db, pages=256)
        finally:
            connection.close()
        row = self.db.execute("SELECT value FROM metadata WHERE key='summary'").fetchone()
        core.require(row is not None, 'index', 'missing cache summary')
        self.summary = core.parse_json(row[0].encode())
        core.require(isinstance(self.summary, dict) and type(self.summary.get('schema')) is int and
                     self.summary['schema'] == core.SCHEMA,
                     'index', 'cache report schema')
        header = self.summary.get('header')
        core.require(isinstance(header, dict) and type(header.get('pointer_bits')) is int and
                     header['pointer_bits'] in (32, 64) and self.summary.get('status') in ('complete', 'complete-with-warnings'),
                     'index', 'invalid cache header')
        marker = self.db.execute("SELECT 1 FROM metadata WHERE key='normalization'").fetchone()
        core.require(marker is None or 'normalized' in tables, 'index', 'missing prepared records')
        core.validate_counts(self.summary.get('counts'))
        observed = dict(self.db.execute('SELECT kind,count(*) FROM records GROUP BY kind'))
        core.require(observed == self.summary.get('records'), 'index', 'cache record counts changed')
        core.require(self.db.execute('PRAGMA foreign_key_check').fetchone() is None, 'index', 'cache relationships changed')
        self.summary['source_integrity'] = self.summary['integrity']
        self.summary['integrity'] = 'cached'
        self.summary['input_kind'] = 'sqlite-index'

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()

    def _prepare(self, addresses, redacted=False):
        self.db.executescript('''
            CREATE TABLE normalized(id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                fingerprint TEXT NOT NULL, stable_id TEXT, category TEXT,
                visibility TEXT, warning INTEGER);
            CREATE UNIQUE INDEX stable_records ON normalized(stable_id);
        ''')
        for identity, raw in self.db.execute('SELECT id,data FROM records'):
            record = json.loads(raw)
            if record.get('module'):
                record['module'] = self.db.execute('SELECT semantic_key FROM records WHERE id=?', (record['module'],)).fetchone()[0]
            payload = encode(normalize(record, addresses, redacted))
            self.db.execute('INSERT INTO normalized VALUES(?,?,?,NULL,?,?,?)',
                            (identity, payload, hashlib.sha256(payload.encode()).hexdigest(),
                             record.get('category', ''), visibility(record), warned(record)))
        # Include descendants in a parent's fingerprint, independent of input
        # ordering. This distinguishes equal display names with different members.
        for kind in ('type', 'assembly'):
            for identity, payload in self.db.execute('''SELECT r.id,n.payload FROM records r
                    JOIN normalized n USING(id) WHERE r.kind=?''', (kind,)):
                digest = hashlib.sha256(payload.encode())
                for child, in self.db.execute('''SELECT n.fingerprint FROM records r
                        JOIN normalized n USING(id) WHERE r.owner=? ORDER BY n.fingerprint''', (identity,)):
                    digest.update(child.encode('ascii'))
                self.db.execute('UPDATE normalized SET fingerprint=? WHERE id=?', (digest.hexdigest(), identity))
        # At most three ownership levels are accepted by the schema. Equal
        # duplicate subtrees receive ordinal suffixes; their contents are equal.
        for level in ("r.owner IS NULL", "r.kind='type'", "r.kind IN ('field','property','method','event')"):
            previous = None
            occurrence = 0
            rows = self.db.execute(f'''SELECT r.id,r.semantic_key,n.fingerprint,coalesce(p.stable_id,'')
                    FROM records r JOIN normalized n USING(id)
                    LEFT JOIN normalized p ON p.id=r.owner WHERE {level}
                    ORDER BY coalesce(p.stable_id,''),r.semantic_key,n.fingerprint''')
            for identity, key, fingerprint, owner in rows:
                group = owner, key, fingerprint
                occurrence = occurrence + 1 if group == previous else 0
                previous = group
                stable = core.identity(owner, key, fingerprint, str(occurrence))
                self.db.execute('UPDATE normalized SET stable_id=? WHERE id=?', (stable, identity))
        core.require(self.db.execute('SELECT count(*) FROM normalized WHERE stable_id IS NULL').fetchone()[0] == 0,
                     'relations', 'unsupported ownership depth')
        self.db.commit()

    def select(self, selection=Selection()):
        """Materialize selected records plus required owners, with exact counts."""
        self.db.execute('DROP TABLE IF EXISTS selected')
        self.db.execute('CREATE TEMP TABLE selected(id TEXT PRIMARY KEY, context INTEGER NOT NULL)')
        conditions, values = [], []
        for value, expression in (
                (selection.assembly, 'a.name'), (selection.namespace, "coalesce(t.namespace,r.namespace)"),
                (selection.category, "coalesce(nt.category,n.category)"),
                (selection.visibility, 'n.visibility'), (selection.member, 'r.kind'),
                (selection.warnings, 'n.warning')):
            if value is not None:
                conditions.append(expression + '=?')
                values.append(value)
        if selection.search is not None:
            conditions.append('instr(r.name,?)>0')
            values.append(selection.search)
        where = ' AND '.join(conditions) if conditions else '1'
        self.db.execute(f'''INSERT INTO selected SELECT r.id,0 FROM records r
            JOIN normalized n USING(id)
            LEFT JOIN records t ON t.id=CASE WHEN r.kind='type' THEN r.id ELSE r.owner END AND t.kind='type'
            LEFT JOIN normalized nt ON nt.id=t.id
            LEFT JOIN records a ON a.id=CASE WHEN r.kind='assembly' THEN r.id ELSE t.owner END AND a.kind='assembly'
            WHERE {where}''', values)
        for unused in range(2):
            self.db.execute('''INSERT OR IGNORE INTO selected SELECT r.owner,1 FROM records r
                JOIN selected s USING(id) WHERE r.owner IS NOT NULL''')
        self.db.execute('''INSERT OR IGNORE INTO selected SELECT l.target,1 FROM links l
            JOIN selected s ON s.id=l.source''')
        counts = dict(self.db.execute('SELECT r.kind,count(*) FROM records r JOIN selected USING(id) GROUP BY r.kind'))
        total = sum(self.summary['records'].values())
        selected = sum(counts.values())
        context = self.db.execute('SELECT count(*) FROM selected WHERE context=1').fetchone()[0]
        header = self.summary['header']
        history = header.get('selection_history', [])
        core.require(isinstance(history, list), 'selection', 'history must be a list')
        history = list(history)
        if 'selection' in header:
            history.append(header['selection'])
        core.require(len(history) <= 64, 'limit', 'selection history')
        core.require(all(isinstance(item, dict) and item.get('scope') in ('all', 'filtered')
                         for item in history), 'selection', 'unknown upstream selection scope')
        filtered = bool(selection.criteria()) or any(item.get('scope') == 'filtered' for item in history)
        return dict(criteria=selection.criteria(), selected=selected, excluded=total-selected,
                    context=context, records=counts, scope='filtered' if filtered else 'all', history=history)

    def records(self, *, canonical=False, selected=True, kind=None):
        join = 'JOIN selected s USING(id)' if selected else ''
        where = 'WHERE r.kind=?' if kind else ''
        rows = self.db.execute(f'''SELECT r.data,n.payload,n.stable_id,p.stable_id FROM records r
            JOIN normalized n USING(id) LEFT JOIN normalized p ON p.id=r.owner {join} {where}
            ORDER BY n.stable_id''', (kind,) if kind else ())
        for raw, payload, stable, owner in rows:
            record = json.loads(payload if canonical else raw)
            if canonical:
                record['id'] = stable
                record['owner'] = owner or ''
                module = json.loads(raw).get('module')
                if module:
                    record['module'] = self.stable(module)
            yield record

    def groups(self):
        return self.db.execute('''SELECT a.name,t.namespace,n.category,count(*) FROM records t
            JOIN records a ON a.id=t.owner JOIN selected s ON s.id=t.id
            JOIN normalized n ON n.id=t.id
            WHERE t.kind='type' GROUP BY a.name,t.namespace,n.category
            ORDER BY a.name,t.namespace,n.category''')

    def type_members(self, identity):
        for data, in self.db.execute('''SELECT r.data FROM records r JOIN selected USING(id)
                JOIN normalized n USING(id) WHERE r.owner=? ORDER BY r.kind,n.stable_id''', (identity,)):
            yield json.loads(data)

    def record(self, identity):
        item = self.db.execute('SELECT data FROM records WHERE id=?', (identity,)).fetchone()
        core.require(item is not None, 'relations', f'missing {identity}')
        return json.loads(item[0])

    def stable(self, identity):
        return self.db.execute('SELECT stable_id FROM normalized WHERE id=?', (identity,)).fetchone()[0]


def create_index(source, destination, *, addresses=False):
    """Publish a prepared query cache; keep the previous index on any failure."""
    destination = pathlib.Path(destination)
    core.require(not destination.is_symlink(), 'path', 'linked index destination')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Report(source, addresses=addresses) as report:
        with tempfile.TemporaryDirectory(prefix='.prepared-index-', dir=destination.parent) as temporary:
            path = pathlib.Path(temporary) / 'index.sqlite'
            connection = sqlite3.connect(path)
            try:
                report.db.backup(connection, pages=256)
            finally:
                connection.close()
            with path.open('r+b') as file:
                os.fsync(file.fileno())
            path.chmod(0o600)
            core.require(not destination.is_symlink(), 'path', 'linked index destination')
            path.replace(destination)
        return report.summary
