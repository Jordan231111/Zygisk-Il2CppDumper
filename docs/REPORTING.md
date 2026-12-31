# Structured reports and offline consumers

Version 1.6 adds opt-in declaration reports alongside the established `dump.cs` output. Collection uses the same validated runtime APIs. Expensive sorting and split-file generation run on the host.

## Collect and transfer

Install the module normally, configure the intended targets, then enable reporting:

```sh
python scripts/set_reporting.py --serial DEVICE structured
```

Force-stop and relaunch the selected app. The setting is an empty regular file at `/data/adb/modules/zygisk_il2cppdumper/structured`; upgrades preserve it. `legacy` disables future structured generations. Neither setting changes targets, verbose logging or existing reports. A malformed/unreadable setting skips collection and logs its stage.

The current process logs `stage=report-complete path=.../files/reports/run-...`. Each completed generation contains `dump.cs`, `declarations.jsonl`, `diagnostics.json` and `manifest.json`. Use the exact directory from that run:

```sh
python scripts/pull_report.py --serial DEVICE \
  --source /data/user/0/PACKAGE/files/reports/run-EXACT-GENERATION \
  --output reports/session-001
python -m reporting inspect reports/session-001
```

Transfers check each file and then validate the complete bundle. Choose a new destination for every generation. Remote cleanup warnings from the transfer helper remain visible. The module does not delete previous generations automatically.

## Publication and limits

A generation starts in a private `.pending-*` directory and becomes visible through one directory rename after all content and the manifest are written. Catchable failures clean its pending files. Abrupt termination can leave a pending directory; consumers never treat it as complete. Publication does not promise directory durability through a power loss.

The transfer helper rejects pending paths, and bundle validation rejects a directory whose resolved name starts with `.pending-`. Valid copied JSON Lines establishes content completeness, not its former publication history; use the current process's publication log when freshness matters.

The separate legacy alias has its own outcome. A valid immutable generation remains available if replacing `dump.cs` fails; the failure log includes `report_available`. The manifest describes only its generation. It does not assert that the alias was updated. Concurrent processes have separate generation names; the legacy alias retains the established last-successful-rename behavior.

The combined native generation is limited to 1 GiB, each JSON record to 32 MiB and each class's C# staging text to 16 MiB. Existing cache/member/deadline limits remain active. Host imports use an 8 MiB SQLite cache plus the current bounded record and database overhead. Offline exports cap aggregate file writes at 4 GiB, including their manifests, and use at most eight workers with a bounded pending queue. Sorting and filename inventories use disk-backed tables.

JSON strings are copied in ordinary spans after UTF-8 validation. The record buffer is reused for small records; capacity above 64 KiB is released before the next declaration so one unusually large record does not retain a large allocation through the remaining report.

## Schema 1

Machine-readable definitions are in [report-v1.schema.json](../schemas/report-v1.schema.json) and [manifest-v1.schema.json](../schemas/manifest-v1.schema.json). The streaming consumer additionally checks whole-report relationships and integrity.

Every line in `declarations.jsonl` is an independently valid UTF-8 JSON object, ending in LF. The first record has `kind: "report"`, schema, pointer width, ABI, tool version, process and name encoding. A final `kind: "end"` record reconciles declaration counts. Unknown schemas/kinds and inconsistent relationships fail validation. The schema version is independent of the tool, Unity, application, metadata and runtime-layout versions.

| Field or record | Meaning |
|---|---|
| `assembly` | Runtime metadata image identity; distinct from its native ELF module |
| `type` | Assembly owner, category, flags, namespace, raw name, declaring-name segments, parent/interfaces and enum storage when available |
| `field`, `property`, `method` | Owning type, name/type availability, raw flags, parameters and associated information |
| `module` | Observed ELF module, load bias, machine and program headers; offsets remain distinct from virtual addresses |
| `evidence` | Independent observations, currently metadata-header version or an explicit unavailable reason |
| `id`, `owner` | Unique identity and ownership within this report; collection-order IDs are not cross-build keys |
| `key`, `owner_key` | SHA-256 of length-prefixed UTF-8 identity components; duplicate semantic keys are retained, never overwritten |
| `name_state` | Explicit `available`, `missing` or `unreadable`; a literal sentinel-like name is still an available name |
| `type_state` | `available`, `unavailable` or `not-applicable` |
| `declaring_names` | Ordered outermost-to-innermost owner-name segments, avoiding ambiguity from dots inside names |
| `flags` | Raw runtime flags, or null when unavailable; property `declaration_flags` separately records accessor-derived presentation flags |
| `implementation_flags`, `token` | Available method modifiers and metadata token; null means unavailable/not collected, not zero |
| `generic` | Optional runtime generic/inflated flags; parameter/argument/constraint collection states are explicit |
| `getter_flags`, `setter_flags` | Independent accessor flags, null for an absent/unavailable accessor |
| `parameters` | Ordered name, type, reference state, flags and default availability; unavailable defaults are not fabricated |
| `va`, `rva`, `file_offset`, `offset` | Optional hexadecimal strings, preserving pointer/integer precision. `offset` is a field offset; `file_offset` is a native file position |
| `module`, `isa` on a method | Native module reference and instruction-set evidence. Thumb tags remain in VA/RVA and are removed when converting to a file offset |
| `value` | Explicit `available`, `null`, `unavailable`, `unsupported`, `not-applicable`, or host-only `redacted` state |
| Available scalar value | Exact little-endian bytes, storage type and display literal; UInt64 values never pass through a floating-point number |
| Available string value | UTF-16LE code units; null and empty strings are separate states. Unpaired code units remain representable |
| `csharp` | Declaration-report presentation. It is not recovered executable C# source |

Names use the reversible `byte-escaped-v1` convention from [CORRECTNESS.md](CORRECTNESS.md): control/invalid bytes become `\xHH`, literal backslashes are doubled, and valid Unicode remains UTF-8. Consumers must use explicit states and IDs instead of guessing from display strings.

Type keys include assembly key, raw name, namespace, declaring display name and each declaring-name segment. Member keys include owner key, kind, name and ordered parameter types/reference states. The same semantic signature may occur more than once. Available tokens and addresses are recorded independently; they do not replace declaration identity.

The manifest records tool/schema version, process, exact sizes/digests, line count, declaration totals and measured collection milliseconds when supplied. Collection time ends before publication; separate native timing logs cover publication. Diagnostics describe omissions and the scope of the declaration contract. General custom attributes, complete generic relationships and original method bodies are not claimed by this collector. The current structured status remains `complete-with-warnings` for those omissions, while `legacy_status` retains the legacy contract's completeness result.

## Query, export and compare

The host library and CLI use Python 3.11+ and its standard library. Run from the checkout:

```sh
python -m reporting index reports/session-001 reports/session-001.sqlite
python -m reporting query reports/session-001.sqlite --search Player --limit 50
python -m reporting query reports/session-001 --search Player --limit 50
python -m reporting export reports/session-001 exports/normalized --profile diff
python -m reporting export reports/session-001 exports/types \
  --format csharp --profile readable --split type --workers 4
python -m reporting export reports/session-001 exports/assemblies --format csharp --split assembly
python -m reporting export reports/session-001 exports/namespaces --format csharp --split namespace
python -m reporting export reports/session-001 exports/table --format csv
python -m reporting export reports/session-001 exports/browser --format html
python -m reporting export reports/session-001 exports/share --profile redacted
python -m reporting compare reports/session-001 reports/session-002 changes.jsonl
```

Filters include exact assembly, namespace, type category, visibility and member category, warning status, and literal name search. Required owners and referenced native modules remain as context. Each selection records selected, excluded and context counts and its criteria. A filtered report never represents itself as the complete source dataset. Unknown visibility is a separate value.

Split filenames use ASCII identities and a path map, avoiding reserved display names, Unicode normalization and case collisions. Existing export directories are refused, preventing stale-file mixing. `files.jsonl` lists every generated payload and digest; `export.json` summarizes the export and identifies its source. Derived JSON Lines can be consumed directly by `inspect` and `index`. Original native bundles use `manifest.json`; derived export directories use the separate export contract.

The diff profile removes presentation, acquisition order and volatile native addresses by default. `--addresses` retains native addresses. Duplicate subtrees receive deterministic identities and equal duplicates retain their multiplicity. Semantic comparison ignores formatting and compares duplicate-aware multisets. If more than one unmatched candidate shares a semantic key, it reports ambiguous additions/removals instead of guessing a pairing.

Redaction removes optional constant values, native locations, paths, presentation, detailed diagnostic strings and unknown extension fields. Stable output IDs are recomputed from the redacted representation. Filter values are redacted while their scope and excluded counts remain explicit. Names and declaration relationships remain visible. CSV/TSV preserve quoted Unicode text exactly; spreadsheet applications may interpret leading formula characters. Paginated HTML escapes report text and shows 100 records at a time.

Filtering provenance survives later exports: an unfiltered export of a filtered input still declares a filtered scope and preserves its selection history. Up to 64 transformation stages are accepted; exceeding that limit fails explicitly.

`legacy` requires an original bundle and unfiltered flat C# output; it copies the verified original C# bytes. `diagnostics` requires `--format diagnostics` and emits only quality/selection summaries. The SQLite index exposes `records`, `links` and `metadata` for direct host queries. Queries, exports and comparisons also accept a versioned prepared index. They copy it to an isolated working database and reuse its normalization where the requested address mode matches. The source index remains unchanged.

Index inputs are derived caches: their version, SQLite integrity, record counts and ownership are checked, and their integrity state is reported as `cached`. This is distinct from revalidating the original native bundle. Rebuild an edited, damaged or unversioned index from its original report. Queries use fixed, parameterized statements; caches containing views or triggers are rejected.

## Version evidence

`python -m reporting evidence evidence.json` accepts a JSON list of independent `kind`, `value`, `origin` and `confidence` objects. Kinds include application version, Unity editor version, metadata version, runtime layout, architecture, platform and report schema. Confidence is `declared`, `observed`, `inferred` or `unverified`. Conflicting values remain separate candidates. Unity releases are sorted numerically, including `9f1` before `10f1`. A metadata header never supplies an inferred Unity version or establishes runtime-layout support.

The optional runtime token/generic/property flag signatures were cross-checked against [versioned API declarations](https://github.com/MlgmXyysd/libil2cpp/blob/master/libil2cpp/Unity_2023.2/2023.2.6f1/il2cpp-api-functions.h) and existing local API inventories. No implementation source from the Rust reference was incorporated. Missing optional exports remain nonfatal.

## Local browser and report history

```sh
python -m reporting serve reports/session-001.sqlite
python -m reporting history add reports/session-001 reports/history
python -m reporting history list reports/history
python -m reporting history prune reports/history --keep 10 --dry-run
python -m reporting history prune reports/history --keep 10
python -m reporting history cleanup reports/history
```

The viewer prints a local URL, binds only to `127.0.0.1` and uses a new session URL each time. It supports literal name search, assembly/namespace/member/visibility/warning filters, paginated results and declaration details. It keeps the index open and requests at most 100 results per page. Detail responses above 4 MiB direct the user to the CLI. Stop it with Ctrl-C. Browser text is inserted as text, and the viewer has no external scripts or network resources.

History accepts native bundles or JSON Lines and stores numbered `report-00000001` directories. Adding never prunes existing entries. Numbers are reserved under a file lock before copying, so failed additions can leave gaps. Publication occurs only after copied content validates. The counter and lock files are reserved history state; preserve them. History metadata is bounded to 10,000 entries and 16 MiB in one operation.

Pruning validates stored payloads and retires a generation by rename before removing its files. It reports planned removals, actual removals and separate publication/cleanup failures. `cleanup` retries recognized retired entries. Unknown directories, modified payloads, symlinks and added user files are preserved. Listing reads entry markers and reports integrity as `unchecked`; pruning verifies the contents. This local history is separate from the app's native generation directories.

## Allocation probe

Configure the host CMake test project with `-DDUMPER_BENCHMARKS=ON` to build `report_allocations`. It serializes the same record 30,000 times and compares a temporary buffer with a reused bounded buffer, reporting C++ allocation counts and requested bytes. This isolates serialization allocations; it does not measure runtime collection, total application allocations or file publication. End-to-end performance must be measured separately with an owned runtime fixture.
