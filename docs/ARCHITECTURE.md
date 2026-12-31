# Runtime architecture and compatibility

## Responsibilities

`main.cpp` owns JNI string lifetimes, the app-provided data directory, and the optional ARM companion bytes captured before specialization. It unloads from unselected apps and system-server processes. It does not retain a `JNIEnv*` for worker use.

`core/target.*` reads the selection before specialization. Only a missing `targets.txt` in an accessible module directory permits the build default. An empty file explicitly selects no processes. Directory or file errors, nonregular files, oversize files and reads inconsistent with the checked file size all leave the selection empty. The helper stages a complete file and renames it so readers see the previous or new list.

`hack.cpp` owns worker creation, the bounded discovery window, platform diagnostics, and the isolated NativeBridge path. Workers are created with checked pthread APIs and detached attributes. JNI native-bridge requests use a small checked wire structure; C++ objects are not shared across native runtimes. The bridge checks advertised callback versions, supports the v7 trampoline API, and uses the bridge's default namespace instead of inventing namespace addresses.

`discovery.cpp` first finds the already loaded `libil2cpp.so`. Periodic fallbacks inspect other linker modules and ELF headers at readable mapping starts. Renamed/mapped candidates need the expected architecture, valid bounded ELF tables, and multiple executable IL2CPP API anchors. It does not force-load an absent engine or scan arbitrary executable signatures across the process.

`il2cpp_api.cpp` binds a small capability table. It tries normal `RTLD_NOLOAD`/`dlsym`, then a bounded in-memory ELF symbol index. Where ordinary ELF files are accessible, missing required exports or enumeration/calibration capability groups can be recovered from `.symtab`; each recovered address must match resident code bytes. APK-embedded file-only symbols and `.gnu_debugdata` are not currently parsed by this fallback. Normal loaded-library handles are held until the dump completes. Namespace fallback handles cannot pin an independently unloading custom runtime.

During API binding, the first unresolved lookup triggers construction of the dynamic symbol index. If all lookups succeed through the linker, binding skips this work. The log field `bounded_ELF_scanned` describes this binding attempt only. Library discovery can inspect ELF tables separately.

`core/elf.*` distinguishes file offsets, ELF virtual addresses, and process load bias. It supports ELF32/ELF64, SYSV/GNU symbol counts, sectionless dynamic lookup, and relative/already-relocated dynamic pointers. Count, extent, alignment, string termination, multiplication/addition and iteration limits precede reads. Symbol indexing is performed once rather than following potentially cyclic hash chains for every API. IFUNC symbols are only supported through the normal linker resolver.

`core/maps.*` parses complete map lines, including spaces, APK paths, anonymous mappings and deleted suffixes. Range lookup uses sorted mappings. ARM64 data tags and ARM Thumb function bits are handled according to their role. Reads use `process_vm_readv` with a lazily opened `/proc/self/mem` fallback and 64-bit file offsets on every ABI, including bounded scatter/gather batches of method pointers after enumeration, rather than installing process-wide signal handlers. A cached non-readable allocator reservation is refreshed when it later becomes committed memory.

On the tested MuMu image, the host mapped some translated ARM64 code as read-only. In a NativeBridge worker, the module can recognize such code within an executable ELF segment. Native workers still require host execute permission. An address outside the selected library can appear as a virtual address with its relative address marked unavailable. The module does not change mapping permissions.

`il2cpp_dump.cpp` owns capability-checked initialization, IL2CPP thread attachment/detachment, assembly snapshots, class/member enumeration and formatting. The preferred path uses image APIs. Legacy reflection invokes managed methods through `il2cpp_runtime_invoke`, checks exceptions, selects `Assembly.Load(string)`, and enumerates returned types through managed enumeration. It does not call generated method bodies with guessed native signatures or index a made-up managed array struct.

`core/output.*` writes incrementally to a private, exclusive temporary file in the destination directory. It checks write, flush and close errors and atomically renames a completed result. The writer declines publication if every image was empty. Secondary process suffixes preserve dots, underscores and hyphens and percent-encode other punctuation, including literal percent signs. The output directory cannot be a symlink. On normal failure only the writer's own temporary file is removed.

`core/format.*` handles checked, reusable class text, name and literal escaping, modifiers, accessor visibility and totals. See the [v1.5.1 output contract](CORRECTNESS.md) for record identity, limits, publication semantics and omissions.

`report/` contains bounded declaration records, member rendering, JSON serialization and immutable-generation publication. Collection retains one class and its current record at a time. The opt-in bundle has a separate outcome from the legacy alias. The host `reporting` package validates records and uses SQLite for sorting, selection, deterministic identity, comparison and export. [REPORTING.md](REPORTING.md) defines schema 1, resource limits and the current collection scope.

## Initialization and private layouts

The old `il2cpp_is_vm_thread(nullptr)` loop was not a valid readiness contract. In one supplied target it dereferenced runtime state before that state existed. Simply waiting for corlib was also insufficient: modern Unity can expose corlib before domain/GC initialization finishes, and some releases lazily create their domain.

The ARM64 adapter in `core/runtime_layout.*` recognizes a limited set of initialization patterns and waits for two consecutive samples that meet its readiness checks. An unfamiliar pattern or a runtime that has yet to initialize can cause a timeout. Other ABIs use corlib availability and a short delay. Neither approach rules out a change in runtime state after the check.

Runtime structures are opaque. Type names go through `Class::FromType` and class-name APIs. This preserves the known-good access path for compact/runtime-derived types that caused direct type-name formatting to fail in the supplied v39 runtimes. Byref/parameter attributes use APIs, with managed reflection available for legacy byref inspection. Available declaring types are qualified with a bounded owner walk. Full generic arguments remain unavailable and omissions are counted. The output remains descriptive dump text, not a compilable C# project.

Method addresses are the remaining private-layout dependency. The adapter obtains two known corlib delegates through APIs, checks pointer-field types, and finds the common method-pointer offset within a bounded prefix. It checks the resulting pointers against executable mappings and only computes RVAs within the selected ELF's load segments. If calibration is unavailable, signatures can still be dumped while addresses are explicitly marked unavailable. No Unity version offsets or application addresses are compiled into the project.

Metadata and code registrations remain owned by IL2CPP. The dumper does not need to decode `global-metadata.dat` tables or locate registration structs to enumerate a functioning runtime. Named metadata mappings are inspected for the common magic/version prefix for diagnostics only. A recognized version number is not a claim of full file-format support.

## Adding a variation

1. Reproduce on an authorized target and record package/process, ABI, Android/page size, Unity version, metadata prefix and load path privately.
2. Identify the failing stage. Distinguish missing/renamed libraries, absent exports, initialization, layout calibration and output errors.
3. Prefer an existing public runtime accessor. Keep binary layout/instruction assumptions in the core adapter instead of spreading offsets through formatting code.
4. Add a synthetic positive fixture and negative/truncated/overflow cases. Test the real integration path and a prior successful app.
5. Add a bounded fallback only when there is a defensible identity check. If no safe strategy is available, keep the failure explicit.
6. Update the runtime matrix and limitations. Never check in proprietary binaries or present a synthetic fixture as a Unity-version test.

The implementation stays in C/C++ because it shares the Zygisk/Android ABI and does not justify a second Rust compiler/FFI pipeline. Small bounded components, explicit ownership and sanitizers address the observed parser problems without a complete rewrite.

The assembly list is copied through the kernel and checked for stable address, count and contents, with three bounded attempts. The image snapshot and the name cache each have an 8 MiB string budget. The type cache has a 32 MiB string budget. The 1 GiB file limit includes all headers. Each class has a 16 MiB formatting limit. These checks bound stored text independently of container overhead. They do not lock the runtime against teardown.

Some tested Unity 2021 and 2022 builds access corlib through a global offset table (GOT) entry. The ARM64 profile accounts for that extra lookup and permits at most two data loads. Other builds of the same Unity version may use different patterns.
