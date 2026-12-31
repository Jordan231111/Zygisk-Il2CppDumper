"""Bounded, disk-backed queries and stable identities for declaration reports."""
import dataclasses
import hashlib
import json
import pathlib
import sqlite3
import tempfile

from . import core


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def normalize(record, addresses=False):
    """Keep declaration semantics, excluding presentation and acquisition order."""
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
    def __init__(self, source, *, addresses=False):
        self.temp = tempfile.TemporaryDirectory(prefix='declaration-query-')
        self.path = pathlib.Path(self.temp.name) / 'index.sqlite'
        self.db = None
        try:
            self.summary = core.import_report(source, self.path)
            self.db = sqlite3.connect(self.path)
            self.db.execute('PRAGMA cache_size=-8192')
            self.db.execute('PRAGMA temp_store=FILE')
            self._prepare(addresses)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        self.temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()

    def _prepare(self, addresses):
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
            payload = encode(normalize(record, addresses))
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
        return dict(criteria=selection.criteria(), selected=selected, excluded=total-selected,
                    context=context, records=counts, scope='filtered' if selection.criteria() else 'all')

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
