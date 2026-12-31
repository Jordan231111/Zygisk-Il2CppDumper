"""The published interchange schemas are checked by an independent validator."""
import copy
import json
import pathlib
import unittest

from jsonschema import Draft202012Validator, ValidationError
from tests.test_reporting import fixture


class SchemaTests(unittest.TestCase):
    def setUp(self):
        root = pathlib.Path(__file__).resolve().parents[1] / 'schemas'
        self.schema = json.loads((root / 'report-v1.schema.json').read_text())
        Draft202012Validator.check_schema(self.schema)
        Draft202012Validator.check_schema(json.loads((root / 'manifest-v1.schema.json').read_text()))
        self.validator = Draft202012Validator(self.schema)

    def test_independent_fixture_records(self):
        for record in fixture():
            self.validator.validate(record)

    def test_wrong_version_and_scalar_encoding_are_rejected(self):
        cases = [dict(fixture()[0], schema=2), dict(fixture()[0], schema=True)]
        field = copy.deepcopy(fixture()[3])
        field['value']['data'] = 'xyz'
        cases.append(field)
        for record in cases:
            with self.subTest(record=record):
                with self.assertRaises(ValidationError):
                    self.validator.validate(record)

    def test_module_requires_architecture_and_segments(self):
        record = copy.deepcopy(fixture()[1])
        record['kind'] = 'module'
        with self.assertRaises(ValidationError):
            self.validator.validate(record)
