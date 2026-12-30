#!/usr/bin/env python3
"""Publish a checked variant and write its provenance last as a commit marker."""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import zipfile

from verify_module import digest, find_readelf, identity, require, verify, verify_manifest


def source_info(root):
    if not (root / '.git').exists():
        return None, None  # Source distribution without a checkout.

    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, text=True, timeout=30).strip()

    return git('rev-parse', 'HEAD'), bool(git('status', '--porcelain', '--untracked-files=normal'))


def publish(archive, destination, variant, properties, package, revision, dirty, build):
    name = identity(properties['version'], variant)
    require(archive.name == name, 'Staged archive version or variant mismatch')
    payload = {'schema': 1, 'revision': revision, 'dirty': dirty, 'variant': variant,
               'version': properties['version'], 'versionCode': properties['versionCode'],
               'package': package, 'build': build, 'archive': name, 'sha256': digest(archive),
               'bytes': archive.stat().st_size}
    manifest = f'zygisk-{variant}.json'
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination, prefix='.publish-') as tmp:
        stage = pathlib.Path(tmp)
        names = [name]
        if variant == 'release':
            names.append('zygisk.zip')
        for filename in names:
            shutil.copyfile(archive, stage / filename)
            require(digest(stage / filename) == payload['sha256'], 'Archive changed during publication')
        (stage / manifest).write_bytes((json.dumps(payload, sort_keys=True, indent=2) + '\n').encode())
        names.append(manifest)
        # Rename each complete file independently. Restore prior files on a
        # catchable failure. A process kill can leave mixed generations, so
        # consumers must validate the marker and both digests before use.
        changed = []
        try:
            for filename in names:
                target = destination / filename
                backup = stage / (filename + '.old')
                require(not target.is_symlink(), f'Refusing linked destination {filename}')
                if target.exists():
                    require(target.is_file(), f'Invalid destination {filename}')
                    if digest(target) == digest(stage / filename):
                        continue
                    shutil.copyfile(target, backup)
                (stage / filename).replace(target)
                changed.append((target, backup))
            verify_manifest(destination / name, destination / manifest, properties, package, variant)
        except BaseException as exc:
            for target, backup in reversed(changed):
                try:
                    if backup.exists():
                        backup.replace(target)
                    else:
                        target.unlink(missing_ok=True)
                except OSError as failure:
                    exc.add_note(f'Could not restore {target}: {failure}')
            raise
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=pathlib.Path)
    parser.add_argument('destination', type=pathlib.Path)
    parser.add_argument('--variant', choices=('release', 'debug'), required=True)
    for key in ('package', 'version', 'code', 'ndk', 'cmake', 'gradle'):
        parser.add_argument('--' + key, required=True)
    args = parser.parse_args()
    try:
        root = pathlib.Path(__file__).resolve().parents[1]
        revision, dirty = source_info(root)
        props, package = verify(args.archive, find_readelf(), args.package)
        require((props['version'], props['versionCode']) == (args.version, args.code),
                'Staged module version mismatch')
        build = {'ndk': args.ndk, 'cmake': args.cmake, 'gradle': args.gradle}
        result = publish(args.archive, args.destination, args.variant, props, package, revision, dirty, build)
    except (ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        notes = '\n'.join(getattr(error, '__notes__', ()))
        parser.exit(1, f'Publication failed: {error}\n{notes}\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
