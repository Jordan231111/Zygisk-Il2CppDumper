"""Independent schema fixtures, exact rejection stages and transactional indexing."""
import contextlib
import copy
import hashlib
import json
import pathlib
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from reporting import core


def key(*parts):
    encoded = b''.join(str(len(s.encode())).encode() + b':' + s.encode() for s in parts)
    return hashlib.sha256(encoded).hexdigest()


def record(kind, name, identity, owner='', owner_key='', **changes):
    value = dict(kind=kind, name=name, id=identity, owner=owner, owner_key=owner_key,
                 key=key(owner_key, kind, name), type='', csharp='', flags=None,
                 value={'state': 'not-applicable'})
    value.update(changes)
    return value


def fixture():
    assembly = record('assembly', 'Fixture.dll', 'a0')
    typ = record('type', 'Example', 't0', 'a0', assembly['key'],
                 namespace='Example', raw_name='Example', declaring_type='', flags=1)
    typ['key'] = key(assembly['key'], 'type', 'Example', 'Example', '')
    field = record('field', '界面😀', 't0.field.0', 't0', typ['key'], type='System.UInt64',
                   flags=86, offset='0x0', value=dict(state='available', type='System.UInt64',
                   encoding='little-endian', data='ffffffffffffffff',
                   literal='18446744073709551615'))
    return [
        dict(kind='report', schema=1, pointer_bits=64, name_encoding='byte-escaped-v1'),
        assembly, typ, field,
        dict(kind='end', status='complete', counts=dict(classes=1, fields=1, properties=0, methods=0))
    ]


class ReportingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.input = self.root / 'input.jsonl'
        self.output = self.root / 'index.sqlite'
        self.rows = fixture()
        self.write()
        core.import_report(self.input, self.output)
        self.previous = self.output.read_bytes()

    def write(self):
        self.input.write_bytes(b''.join(
            (json.dumps(r, ensure_ascii=False) + '\n').encode() for r in self.rows))

    def rejected(self, stage):
        with self.assertRaises(core.ReportError) as failure:
            core.import_report(self.input, self.output)
        self.assertEqual(failure.exception.stage, stage, str(failure.exception))
        self.assertEqual(self.output.read_bytes(), self.previous)
        self.assertFalse(list(self.root.glob('.report-index-*')))

    def test_unicode_and_maximum_integer_remain_exact(self):
        result = core.inspect_report(self.input)
        self.assertEqual(result['records'], dict(assembly=1, type=1, field=1))
        with contextlib.closing(sqlite3.connect(self.output)) as db:
            data = json.loads(db.execute("SELECT data FROM records WHERE kind='field'").fetchone()[0])
        self.assertEqual(data['name'], '界面😀')
        self.assertEqual(data['value']['literal'], str(2**64 - 1))
        self.assertEqual(int.from_bytes(bytes.fromhex(data['value']['data']), 'little'), 2**64 - 1)

    def test_duplicate_identity_is_rejected(self):
        self.rows.insert(-1, copy.deepcopy(self.rows[-2]))
        self.rows[-1]['counts']['fields'] = 2
        self.write()
        self.rejected('index')

    def test_duplicate_semantic_key_preserves_both_records(self):
        second = copy.deepcopy(self.rows[-2])
        second['id'] = 't0.field.1'
        self.rows.insert(-1, second)
        self.rows[-1]['counts']['fields'] = 2
        self.write()
        result = core.import_report(self.input, self.output)
        self.assertEqual(result['duplicate_keys'], 1)
        self.assertEqual(result['records']['field'], 2)

    def test_invalid_key(self):
        self.rows[-2]['key'] = '0' * 64
        self.write()
        self.rejected('identity')

    def test_missing_owner_and_incorrect_owner_kind(self):
        for owner in ('missing', 'a0'):
            with self.subTest(owner=owner):
                row = self.rows[-2]
                row['owner'] = owner
                row['owner_key'] = '1' * 64 if owner == 'missing' else self.rows[1]['key']
                row['key'] = key(row['owner_key'], 'field', row['name'])
                self.write()
                self.rejected('relations')

    def test_missing_end_marker(self):
        self.rows.pop()
        self.write()
        self.rejected('completion')

    def test_unrelated_counts_do_not_satisfy_validation(self):
        self.rows[-1]['counts']['fields'] = 0
        self.write()
        self.rejected('counts')

    def test_unsupported_and_boolean_schema(self):
        for schema in (2, True):
            with self.subTest(schema=schema):
                self.rows[0]['schema'] = schema
                self.write()
                self.rejected('schema')

    def test_duplicate_keys_and_nonfinite_json(self):
        for raw in (b'{"kind":"report","kind":"end"}\n',
                    b'{"kind":"report","value":NaN}\n',
                    b'{"kind":"report","value":1e999}\n',
                    b'{"kind":"report","value":"\\ud800"}\n'):
            with self.subTest(raw=raw):
                self.input.write_bytes(raw)
                self.rejected('json')

    def test_oversized_line(self):
        with patch.object(core, 'MAX_LINE', 16):
            self.rejected('limit')

    def test_invalid_scalar_width(self):
        self.rows[-2]['value']['data'] = 'ff'
        self.write()
        self.rejected('value')

    def test_boolean_and_fractional_counters_are_rejected(self):
        for value in (True, 1.0, -1):
            with self.subTest(value=value):
                self.rows[-1]['counts']['missing_names'] = value
                self.write()
                self.rejected('counts')

    def test_native_module_offsets_and_thumb_tag(self):
        module = record('module', 'fixture.so', 'module0', machine=40, load_bias='0x4000',
                        segments=[dict(kind=1, flags=5, offset='0x200', vaddr='0x1000',
                                       file_size='0x20', memory_size='0x30')])
        method = record('method', 'Call', 'method0', 't0', self.rows[2]['key'], type='System.Void',
                        module='module0', isa='thumb', va='0x5011', rva='0x1011',
                        file_offset='0x210', parameter_count=0, parameters=[])
        self.rows[0]['pointer_bits'] = 32
        self.rows[1:1] = [module]
        self.rows.insert(-1, method)
        self.rows[-1]['counts']['methods'] = 1
        self.write()
        core.inspect_report(self.input)
        for field, value, stage in (('file_offset', '0x211', 'address'), ('va', '0x6011', 'address'),
                                    ('va', '0x100000000', 'address'), ('module', 'missing', 'relations'),
                                    ('module', 'a0', 'relations')):
            with self.subTest(field=field, value=value):
                previous = method[field]
                method[field] = value
                self.write()
                self.rejected(stage)
                method[field] = previous

    def test_owner_name_segments_preserve_ambiguous_display_names(self):
        typ = self.rows[2]
        typ['declaring_type'] = 'Example.A.B'
        typ['declaring_names'] = ['A', 'B']
        first = core.record_key(typ)
        typ['declaring_names'] = ['A.B']
        self.assertNotEqual(first, core.record_key(typ))

    def test_manifest_digest_failure_preserves_previous_index(self):
        directory = self.root / 'bundle'
        directory.mkdir()
        (directory / 'declarations.jsonl').write_bytes(self.input.read_bytes())
        (directory / 'dump.cs').write_text('fixture\n', encoding='utf-8')
        counts = self.rows[-1]['counts']
        (directory / 'diagnostics.json').write_text(json.dumps(dict(schema=1, counts=counts)), encoding='utf-8')
        files = {}
        for name in core.FILES:
            raw = (directory / name).read_bytes()
            files[name] = dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        manifest = dict(schema=1, status='complete', counts=counts,
                        records=len(self.rows), files=files)
        (directory / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        result = core.inspect_report(directory)
        self.assertEqual(result['integrity'], 'verified')
        (directory / 'dump.cs').write_text('changed\n', encoding='utf-8')
        with self.assertRaises(core.ReportError) as error:
            core.import_report(directory, self.output)
        self.assertEqual(error.exception.stage, 'integrity')
        self.assertEqual(self.output.read_bytes(), self.previous)

    def test_queries_are_data(self):
        self.rows[-2]['name'] = "'; DROP TABLE records;--"
        self.rows[-2]['key'] = key(self.rows[2]['key'], 'field', self.rows[-2]['name'])
        self.write()
        core.import_report(self.input, self.output)
        with contextlib.closing(sqlite3.connect(self.output)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM records').fetchone()[0], 3)
