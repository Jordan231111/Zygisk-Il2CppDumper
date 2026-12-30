"""Exercise the actual publication path in an isolated output directory."""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import verify_module as verify

with patch.dict(sys.modules, {'verify_module': verify}):
    from scripts import publish_module as publisher


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.out = self.root / 'out'
        self.manifest = self.out / 'zygisk-release.json'
        self.alias = self.out / 'zygisk.zip'
        self.revision = '1' * 40
        self.build = dict(gradle='9.9.4', cmake='4.5.2', ndk='30.0.16248370')
        self.old = self.publish('v1.4.3', b'old', code=6)

    def publish(self, version, raw, code=8, variant='release', dirty=False):
        archive = self.root / verify.identity(version, variant)
        archive.write_bytes(raw)
        props = dict(version=version, versionCode=str(code))
        publisher.publish(archive, self.out, variant, props, 'sample.app', self.revision, dirty, self.build)
        return props

    def check(self, props):
        verify.verify_manifest(self.alias, self.manifest, props, 'sample.app', 'release', self.revision)

    def test_transition_debug_isolation_and_stale_alias_repair(self):
        self.check(self.old)
        props = self.publish('v1.5.1', b'new')
        self.publish('v1.5.1', b'debug', variant='debug')
        self.check(props)
        self.assertEqual((self.out / verify.identity('v1.4.3', 'release')).read_bytes(), b'old')
        self.alias.write_bytes(b'old')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.check(props)
        self.publish('v1.5.1', b'new')
        self.check(props)
        (self.out / verify.identity('v1.5.1', 'release')).write_bytes(b'old')
        with self.assertRaisesRegex(ValueError, 'stale published archive'):
            self.check(props)

    def test_failed_rename_or_interruption_at_every_publication_step(self):
        original = pathlib.Path.replace
        for name in (verify.identity('v1.5.1', 'release'), self.alias.name, self.manifest.name):
            for exc in (OSError, KeyboardInterrupt):
                with self.subTest(name=name, error=exc):
                    def interrupted(source, target):
                        if target.name == name and not source.name.endswith('.old'):
                            raise exc('fixture interruption')
                        return original(source, target)

                    with patch.object(pathlib.Path, 'replace', interrupted), self.assertRaises(exc):
                        self.publish('v1.5.1', b'new')
                    self.check(self.old)
                    self.assertFalse(list(self.out.glob('.publish-*')))
                    self.assertFalse((self.out / verify.identity('v1.5.1', 'release')).exists())

    def test_same_version_replacement_rolls_back(self):
        previous = self.publish('v1.5.1', b'one')
        with patch.object(publisher, 'verify_manifest', side_effect=ValueError('post-check')):
            with self.assertRaisesRegex(ValueError, 'post-check'):
                self.publish('v1.5.1', b'two')
        self.check(previous)
        self.assertEqual(self.alias.read_bytes(), b'one')

    def test_manifest_rejects_inconsistent_identity(self):
        data = json.loads(self.manifest.read_bytes())
        for key, value, message in (('variant', 'debug', 'variant'), ('version', 'v1.5.1', 'identity'),
                                    ('package', 'other.app', 'identity'), ('versionCode', '8', 'identity'),
                                    ('revision', '0' * 40, 'revision'), ('dirty', True, 'dirty'),
                                    ('build', {}, 'parameters'), ('sha256', '0' * 64, 'digest')):
            with self.subTest(key=key):
                self.manifest.write_text(json.dumps({**data, key: value}), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, message):
                    self.check(self.old)

    def test_verifier_describes_alignment_scope(self):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['verify_module.py', 'module.zip']), \
                patch.object(verify, 'verify', return_value=(self.old, 'sample.app')), \
                patch.object(verify, 'find_readelf', return_value='fixture'), \
                contextlib.redirect_stdout(output):
            verify.main()
        self.assertIn('16 KiB PT_LOAD alignment verified for arm64-v8a and x86_64 only', output.getvalue())
