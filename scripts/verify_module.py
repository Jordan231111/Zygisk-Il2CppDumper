#!/usr/bin/env python3
"""Validate an installable module, including when Python optimization is enabled."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile

ABIS = {'armeabi-v7a': (1, 40), 'arm64-v8a': (2, 183), 'x86': (1, 3), 'x86_64': (2, 62)}
PACKAGE = r'[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+'
TARGET_RECORD = b'zygisk_il2cppdumper.target='
ENTRY_POINTS = {'zygisk_module_entry', 'JNI_OnLoad'}
REQUIRED = {'module.prop', 'customize.sh', 'META-INF/com/google/android/update-binary',
            'META-INF/com/google/android/updater-script', 'NOTICE.md',
            'licenses/PROJECT-MIT.txt', 'licenses/XDL-MIT.txt', 'licenses/LLVM.txt'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def find_readelf(explicit=None):
    if explicit:
        found = shutil.which(explicit)
        require(found, f'Cannot execute readelf: {explicit}')
        return found
    executable = 'llvm-readelf.exe' if os.name == 'nt' else 'llvm-readelf'
    for variable in ('ANDROID_NDK', 'ANDROID_NDK_HOME'):
        if root := os.environ.get(variable):
            for candidate in pathlib.Path(root).glob(f'toolchains/llvm/prebuilt/*/bin/{executable}'):
                if candidate.is_file():
                    return str(candidate)
    found = shutil.which(executable)
    require(found, 'llvm-readelf not found; pass --readelf or set ANDROID_NDK to the build NDK')
    return found


def check_elf(raw, abi, record):
    elf_class, machine = ABIS[abi]
    is64 = elf_class == 2
    size, stride = (64, 56) if is64 else (52, 32)
    require(len(raw) >= size and raw[:7] == b'\x7fELF' + bytes([elf_class, 1, 1]),
            f'{abi}: invalid or truncated ELF header')
    kind, actual_machine, version = struct.unpack_from('<HHI', raw, 16)
    require((kind, actual_machine, version) == (3, machine, 1), f'{abi}: wrong ELF identity')
    offset = struct.unpack_from('<Q' if is64 else '<I', raw, 32 if is64 else 28)[0]
    header_size, entry_size, count = struct.unpack_from('<HHH', raw, 52 if is64 else 40)
    require(header_size == size and entry_size == stride and 0 < count <= 4096,
            f'{abi}: invalid program header dimensions')
    require(offset >= size and offset + count * stride <= len(raw),
            f'{abi}: program headers outside file')
    executable = False
    record_at = raw.find(record)
    record_loaded = False
    for index in range(count):
        at = offset + index * stride
        if struct.unpack_from('<I', raw, at)[0] != 1:
            continue
        flags = struct.unpack_from('<I', raw, at + (4 if is64 else 24))[0]
        if is64:
            file_offset, address, _, filesz, memsz, alignment = struct.unpack_from('<6Q', raw, at + 8)
        else:
            file_offset, address, _, filesz, memsz, _, alignment = struct.unpack_from('<7I', raw, at + 4)
        require(filesz <= memsz and file_offset + filesz <= len(raw), f'{abi}: invalid load segment')
        require(address + memsz <= 1 << (64 if is64 else 32), f'{abi}: load address overflow')
        require(alignment > 0 and alignment & (alignment - 1) == 0,
                f'{abi}: invalid segment alignment')
        require(file_offset % alignment == address % alignment, f'{abi}: incongruent load segment')
        if is64:
            require(alignment >= 16384, f'{abi}: not 16 KB aligned')
        if flags & 1 and filesz:
            executable = True
        # A string in debug data or trailing bytes is not a runtime target record.
        if flags & 4 and file_offset <= record_at and record_at + len(record) <= file_offset + filesz:
            record_loaded = True
    require(executable, f'{abi}: no executable load segment')
    require(record_loaded and raw.count(TARGET_RECORD) == 1,
            f'{abi}: missing, ambiguous or mismatched compiled target record')


def verify(archive_path, readelf, expect_package=None):
    with zipfile.ZipFile(archive_path) as archive, tempfile.TemporaryDirectory() as temporary:
        entries = archive.infolist()
        members = {item.filename for item in entries}
        require(len(members) == len(entries), 'Duplicate ZIP members')
        require(sum(item.file_size for item in entries) <= 256 * 1024 * 1024, 'Oversized module ZIP')
        for item in entries:
            path = pathlib.PurePosixPath(item.filename)
            require(item.filename and not path.is_absolute() and '..' not in path.parts
                    and '\\' not in item.filename and ':' not in item.filename
                    and '\0' not in item.orig_filename, f'Unsafe ZIP path: {item.filename!r}')
            require(path.as_posix() + ('/' if item.is_dir() else '') == item.orig_filename,
                    f'Noncanonical ZIP path: {item.filename!r}')
            kind = stat.S_IFMT(item.external_attr >> 16)
            require(kind in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG),
                    f'Unexpected file type in ZIP: {item.filename}')
        expected = {f'zygisk/{abi}.so' for abi in ABIS}
        actual = {name for name in members if name.startswith('zygisk/') and not name.endswith('/')}
        require(actual == expected, f'Wrong ABI payloads: {sorted(actual)}')
        require(REQUIRED <= members, f'Missing module files: {sorted(REQUIRED - members)}')
        files = REQUIRED | expected
        directories = {f'{parent}/' for name in files for parent in pathlib.PurePosixPath(name).parents
                       if parent.parts}
        extra = members - files - directories
        require(not extra, f'Unexpected module files: {sorted(extra)}')
        require(archive.testzip() is None, 'ZIP CRC failure')
        for name in REQUIRED:
            raw = archive.read(name)
            require(raw and b'\r' not in raw and b'\0' not in raw, f'{name}: expected nonempty LF text')
        properties = {}
        for line in archive.read('module.prop').decode('utf-8').splitlines():
            if not line or line.startswith('#'):
                continue
            key, separator, value = line.partition('=')
            require(separator and key not in properties, f'Invalid/duplicate property: {key}')
            properties[key] = value
        require(properties.get('id') == 'zygisk_il2cppdumper', 'Wrong module id')
        require('unmountModules' not in properties, 'Obsolete unmount option in module.prop')
        for key in ('name', 'version', 'author', 'description'):
            require(properties.get(key) and '${' not in properties[key], f'Invalid property: {key}')
        require(re.fullmatch(r'[1-9][0-9]*', properties.get('versionCode', '')), 'Invalid versionCode')
        description = properties['description']
        target = re.search(rf'(?:^| )Default target: ({PACKAGE})\.\Z', description)
        require(target and description.count('Default target: ') == 1,
                'Invalid default target in module.prop')
        package = target.group(1)
        require(expect_package is None or package == expect_package, 'Wrong default target in module.prop')
        record = TARGET_RECORD + package.encode('ascii') + b'\0'
        for abi in ABIS:
            raw = archive.read(f'zygisk/{abi}.so')
            check_elf(raw, abi, record)
            library = pathlib.Path(temporary) / f'{abi}.so'
            library.write_bytes(raw)
            dynamic = subprocess.check_output([readelf, '--dynamic', str(library)], text=True, timeout=30)
            require('libc++_shared.so' not in dynamic, f'{abi}: module must use static C++ runtime')
            symbols = subprocess.check_output([readelf, '--dyn-syms', '--wide', str(library)],
                                              text=True, timeout=30)
            exported = set()
            functions = set()
            for line in symbols.splitlines():
                columns = line.split()
                if (len(columns) >= 8 and columns[0].rstrip(':').isdigit()
                        and columns[4] in ('GLOBAL', 'WEAK', 'UNIQUE', 'GNU_UNIQUE')
                        and columns[6] != 'UND'):
                    exported.add(columns[7])
                    if columns[3:6] == ['FUNC', 'GLOBAL', 'DEFAULT'] and columns[6].isdigit():
                        functions.add(columns[7])
            require(ENTRY_POINTS <= functions, f'{abi}: missing or invalid entry point')
            require(exported <= ENTRY_POINTS, f'{abi}: leaked exports {exported - ENTRY_POINTS}')

    return properties, package


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def identity(version, variant):
    require(re.fullmatch(r'v[0-9]+(?:\.[0-9]+){2}', version), 'Unexpected module version')
    require(variant in ('release', 'debug'), 'Invalid variant')
    return f'zygisk-il2cppdumper-{version}-{variant}.zip'


def verify_manifest(archive, manifest, properties, package, variant, revision=None):
    require(manifest.stat().st_size <= 16384, 'Oversized provenance file')
    info = json.loads(manifest.read_bytes())
    require(isinstance(info, dict) and info.get('schema') == 1, 'Unknown provenance schema')
    require(info.get('variant') == variant, 'Wrong variant in manifest')
    name = identity(properties['version'], variant)
    require(info.get('archive') == name and info.get('package') == package and
            all(info.get(key) == properties[key] for key in ('version', 'versionCode')),
            'Manifest and module identity differ')
    build = info.get('build')
    require(isinstance(build, dict) and all(isinstance(build.get(k), str) and build[k]
            for k in ('cmake', 'gradle', 'ndk')), 'Missing build parameters')
    if revision is not None:
        require(re.fullmatch('[0-9a-f]{40,64}', revision) and info.get('revision') == revision
                and info.get('dirty') is False, 'Wrong revision or dirty build')
    require(archive.stat().st_size == info.get('bytes') and digest(archive) == info.get('sha256'),
            'Stale archive or digest mismatch')
    for filename in ([name, 'zygisk.zip'] if variant == 'release' else [name]):
        other = manifest.parent / filename
        require(not other.is_symlink() and other.is_file() and digest(other) == info['sha256'],
                f'Missing or stale published archive: {filename}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=pathlib.Path)
    parser.add_argument('--readelf', help='NDK llvm-readelf executable (auto-detected from ANDROID_NDK/PATH)')
    parser.add_argument('--expect-package', help='Verify both the description and compiled default target')
    parser.add_argument('--manifest', type=pathlib.Path, help='Check local build provenance and siblings')
    parser.add_argument('--variant', choices=['debug', 'release'], default='release')
    parser.add_argument('--expect-revision', help='Require a clean build at the specified full commit')
    args = parser.parse_args()
    if args.expect_revision and not args.manifest:
        parser.error('--expect-revision requires --manifest')
    if args.expect_package is not None and not re.fullmatch(PACKAGE, args.expect_package):
        parser.error('--expect-package must be an Android package name')
    try:
        properties, package = verify(args.archive, find_readelf(args.readelf), args.expect_package)
        if args.manifest:
            verify_manifest(args.archive, args.manifest, properties, package, args.variant,
                            args.expect_revision)
    except (ValueError, OSError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        parser.exit(1, f'{args.archive}: {error}\n')
    print(f'{args.archive}: four ABIs, target, exports and static runtime OK. '
          '16 KiB PT_LOAD alignment verified for arm64-v8a and x86_64 only')


if __name__ == '__main__':
    main()
