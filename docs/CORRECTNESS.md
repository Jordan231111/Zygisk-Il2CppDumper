# Checking v1.5.2 output

## Build identity

Build with Python 3.11 or later on the path alongside the pinned native tools. Use
`-PpythonExecutable=/absolute/path/to/python` to choose another interpreter.
Assembly now verifies the staged ZIP against the configured package and module
version before copying it into `out/`. A Git checkout records the revision and
working-tree state. A source archive without Git records both as null.

Run this check from a clean checkout after a Release build. Replace the sample
package with the one used for that build.

```sh
python -W error -O scripts/verify_module.py out/zygisk.zip \
  --expect-package com.example.fixture --manifest out/zygisk-release.json \
  --expect-revision "$(git rev-parse HEAD)"
```

The marker identifies the versioned ZIP, build variant, target package, Gradle,
NDK and CMake versions, byte count and SHA-256. The verifier checks the current
archive against that marker and requires the Release alias and sibling archive
to match it. Use `--variant debug --manifest out/zygisk-debug.json` with the
versioned Debug archive. The source revision check rejects dirty and unknown
builds. A matching digest detects stale or changed files. It provides no
publisher authentication. Git checkout and fetch leave previously built files
alone.

Each file is renamed separately and the marker is written last. Ordinary
publication errors trigger rollback. After abrupt termination a mismatch
requires a new build. Avoid concurrent builds in the same output directory.
A failed lint or test run can coexist with a valid package. For validation
use a successful full run on the same commit and package. CI logs the marker
and retains the one installable ZIP. Standalone ZIP verification without a
marker checks the package contents only.

## Configuration and collection

The configuration helper stages the entire selection. On a failed final rename
or a catchable interruption it attempts to restore the original logging flag.
Check stderr for `targets=unchanged verbose=unchanged`. If rollback itself
fails, the message gives the committed logging state and the location of any
preserved backup. Avoid concurrent changes. Readers can observe the two
renames separately. A hard kill or a lost connection can leave the outcome
unknown. Reapply the same settings and check the result before relaunch.

The transfer helper reports `transfer=verified` and the SHA-256 on stdout after
replacement. A cleanup-only failure prints `cleanup=failed` with the staging
path on stderr and preserves exit status zero. A validation or transfer error
before replacement returns a nonzero status and retains the previous file.
A second cleanup error is also reported. Check cleanup warnings even on success.

## Reading a report

The default file remains descriptive UTF-8 C#-style text. Existing image, DLL,
namespace, member-group and method-address lines remain available. Consumers
should ignore unfamiliar comment lines. In particular, a new type comment
contains the zero-based image index and the report-wide type ordinal.
Within that type, use the member group and zero-based ordinal, including
unresolved property records, to identify each record. These identifiers
distinguish even duplicate declarations within the file. They depend on
enumeration order. Comparisons across builds need separate semantic matching.

Names preserve valid UTF-8, except control bytes, the Unicode line separators
and the escape character. Read two backslashes as a literal backslash.
Read `\xHH` as exactly one source byte, then continue with the next character.
Decode escapes once, without interpreting the recovered bytes as new escapes.
Literal names matching reserved placeholders have their first byte escaped.
Older dumps could contain literal backslashes, lossy question marks and
malformed bytes. Use the new rules only for the revised format. A legacy
viewer may substitute a question mark at display time for each recovered
ASCII control byte. This transformation loses information.

The last `// Report:` comment records counts. Confirm the matching
`stage=complete` log and path to establish that this invocation published the
file. The status is `complete` or `complete-with-warnings` within this
declaration contract. Failed or timed-out operations do not publish a footer
over an older report. A previous successful file may still exist.

| Field | Interpretation |
|---|---|
| classes, fields, properties, methods | Emitted records. Includes unknown and inconsistent property comments. |
| missing_names, unreadable_names, repaired_names | Null names, failed reads and escaped input strings. Counts reflect formatter lookups. Cache hits do not repeat repairs. |
| missing_types, incomplete_owners, incomplete_generics | Unresolved types, unavailable or cyclic ownership and names with generic arity whose complete arguments cannot be established. |
| unavailable_values, incomplete_properties, missing_parameters | Unknown or unsupported literals/defaults, invalid accessor descriptions and missing parameter or byref information. |
| missing_va, missing_rva, partial_addresses | Absent absolute addresses, absent relative addresses and absolute-only methods respectively. The second count equals the sum of the other two. |
| empty_images | Enumerated images with no classes. An entirely empty result fails publication. |

The legacy log fields `unavailable_addresses` and `invalid_names` correspond
to missing VA and unreadable name counts. Name and type cache hit totals are
diagnostic only. A missing optional API need not be a fatal failure.

Property index parameters appear after the metadata name in brackets. The
last setter parameter supplies its value type. Restricted accessor visibility
is placed beside that accessor. Inconsistent signatures get a diagnostic
instead of a merged declaration. Constants require literal and static flags.
Ordinary primitives require corroborating core-library type identity. Enums
use the declared integral base type. String values are bounded to 65,536
UTF-16 code units. Null, empty and unknown values are distinct. Unsupported
values are marked. The runtime value getter has no independent success code.

Generic arity and available owner names are retained. Constraints, complete
instantiations, events, arbitrary attributes and executable method bodies are
outside this contract. An observed metadata version alone cannot establish
Unity or runtime-layout compatibility.

## Publication and test boundaries

Ordinary process names retain the established percent encoding. If a name
would exceed 232 bytes, a reserved `dump-~` prefix and two deterministic
64-bit checksums leave room for the temporary suffix. Two different process
names can still produce the same filename. Check the escaped process name
in the report comment to identify the writer.

A successful rename replaces the old file atomically. With concurrent writers
the last successful rename wins, regardless of start time. No directory sync
guarantees persistence after power loss. A killed writer can leave a private
temporary file. Other writers leave it alone.

The host tests exercise the formatter, file boundaries, interrupted writes,
maps, configuration and ELF parsing. Android fixtures additionally check
real entry callbacks with stubbed JNI data, simulated worker scheduling,
discovery timeout, JNI request acceptance and failure, and synthetic
declaration output. The scheduling fixture never delivers a translated
payload to an app. Compilation, callback tests, emulator execution and
real provider or physical-device testing are separate levels of evidence.

### Native and translated fixture

On an isolated emulator, build the root Android CMake project for arm64-v8a
as in the README. Then build the two test libraries and run the APK probe
using the SDK and JDK on the build path.

```sh
cmake --build build/android --target declaration_fixture il2cpp
python tests/android/run_fixture.py --serial emulator-5554 --build-dir build/android
```

For an x86_64 emulator that advertises the ARM64 ABI and an active native
bridge, add `--translated`. An unsupported host fails explicitly. The script
packages only ARM64 binaries and a self-test, signs with a disposable test
identity and refuses to replace an existing fixture. It uninstalls the app
after the run. The APK uses Android's normal JNI loader, a private cache and
an entirely synthetic runtime. It checks ordinary success, calibration
warnings, empty-report failure, declaration details and enum handling without
primitive lookup. This covers guest execution independently of the callback
mocks. It does not exercise a root provider's delivery of the module.

For an installed-module lifecycle test, select
`org.example.declarationfixture` in the module's target list before launch,
then run the APK probe with `--zygisk --repeat 10`. The probe initializes
the synthetic runtime and checks the file produced independently by the
installed module. It never calls `dump_runtime` in this mode. Each trial
clears only the disposable test app, and the script refuses to replace an
existing fixture installation.

Use `--repeat 10` without `--zygisk` as a control, after excluding the fixture
from the installed module's target list. The direct-loader control exercises
collection after Android loads the library. A provider must keep module code
executable after post-specialization callbacks can start a worker. Transient
replacement of those executable mappings can crash a worker before the
synthetic runtime or a real app has initialized. A successful direct-loader
control alone does not verify that provider lifecycle.

## Allocation failure and cleanup

Version 1.5.2 keeps the declaration format unchanged. Output construction now
uses a local resource guard: failed construction closes its directory descriptor
and removes only its own temporary file. Existing candidate filenames are never
treated as owned files. Cleanup avoids allocating C++ strings and reports failed
close/unlink operations separately.

The regression test injects persistent allocation failures into exception-enabled
component builds and checks descriptor counts, earlier output and pre-existing
temporary files. Production retains `-fno-exceptions`; a process-level allocation
abort or external kill cannot promise destructor cleanup. A hidden temporary file
after such termination remains an incomplete output.
