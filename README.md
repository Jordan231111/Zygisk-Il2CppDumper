# Zygisk-Il2CppDumper

**English** | [简体中文](README.zh-CN.md)

Dump IL2CPP types, members and available native method addresses from a running Android app. **Requires root and a working Zygisk provider** (Magisk, or a compatible provider on KernelSU/APatch). Compatibility depends on the app's runtime; this is not a universal dumper.

## How to use

1. **Fork this repository**, then open **Actions → Build and test → Run workflow** in your fork. Enable workflows if GitHub asks.
2. Enter the app's **package name** (for example, `com.example.game`) and run the workflow.
3. Open the successful run and download **`zygisk.zip`** from its artifacts.
4. In your root manager's **Modules → Install from storage**, select `zygisk.zip`, then **reboot**.
5. **Open the app** and allow the dump to finish.
6. Use a **root file manager** to copy `dump.cs` from:

   ```text
   /data/user/0/PACKAGE/files/dump.cs
   ```

   Replace `PACKAGE` with the package name entered in step 2.

Already have a module ZIP? Start at step 4. There is no module-unmount checkbox or runtime toggle. See [current review and tested limits](docs/REVIEW_2026-12.md) and the [historical application matrix](docs/FINAL_REVIEW.md). [Report an issue](https://github.com/Jordan231111/Zygisk-Il2CppDumper/issues).

---

<details>
<summary>Build locally instead of using GitHub Actions</summary>

Use JDK 25 LTS, Python 3.11+, and Android SDK tools. JDK 21 also builds the project. Gradle is supplied by the checksum-verified wrapper.

```sh
git clone --branch master --recurse-submodules https://github.com/Jordan231111/Zygisk-Il2CppDumper.git
cd Zygisk-Il2CppDumper

android sdk install platforms/android-37.2
android sdk install build-tools/37.0.0
android sdk install ndk/30.0.16248370

python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
# Set ANDROID_HOME to your SDK directory and JAVA_HOME to your JDK if needed.
./gradlew :module:assembleRelease '-PtargetPackage=com.example.authorizedapp'
```

The pinned build uses AGP 9.5.3, Gradle 9.9.4, NDK r30, CMake 4.5.2 and Ninja 1.13.2. Activate the virtual environment so AGP finds CMake/Ninja on `PATH`. KGP 2.5.0 is a build-time override for AGP's embedded Kotlin plugin compatibility with Gradle 9.9; Kotlin remains disabled in the module.

On Windows, use `.venv\Scripts\python.exe` and `gradlew.bat`, and quote the entire `'-PtargetPackage=com.example.authorizedapp'` argument in PowerShell. Add `.venv\Scripts` to the current shell's `PATH`. AGP can mistake pip's Windows CMake launcher for a Unix installation. Print the native installation path:

```powershell
.\.venv\Scripts\python.exe -c "import cmake, pathlib; print('cmake.dir=' + pathlib.Path(cmake.CMAKE_BIN_DIR).parent.as_posix())"
```

Add that line to the ignored `local.properties` file, preserving any existing `sdk.dir` line. Set `ANDROID_HOME` to your SDK and `JAVA_HOME` to your JDK. This selects the real `bin/cmake.exe` instead of a nonexistent `.venv/bin/cmake.exe`.

Outputs are `out/zygisk-il2cppdumper-v1.5.0-release.zip` and, for `:module:assembleDebug`, the corresponding Debug ZIP. These are modules, not APKs. Release and Debug both isolate their C++ symbols and statically link the C++ runtime. Debug retains native debugging information before AGP's packaging strip step; unstripped binaries are under `module/build/intermediates/cxx/`.

Release builds also produce `out/zygisk.zip`, a byte-identical copy of the versioned Release module. Both supported build routes use the same Gradle packaging task:

- **Local:** run the Release command above and install `out/zygisk.zip`.
- **GitHub Actions:** use the steps at the top of this page. Manual runs build the Release ZIP by default. Leave **full_validation** unchecked for the normal download. Each successful run publishes only `zygisk.zip`; diagnostic details remain in the workflow logs.

The library has no Java/Kotlin/AndroidX runtime dependencies. Its compile SDK is 37.2; a native Zygisk module inherits the target app's Android behavior and cannot change the app's target SDK.

</details>

<details>
<summary>Use multiple apps or change targets (optional targets.txt)</summary>

**Optional:** one installed module can dump several apps. You can also change its targets without rebuilding or reinstalling it.

Without a target file, the module uses the single package entered in GitHub Actions or supplied with `-PtargetPackage`, as before. To override that default, create `/data/adb/modules/zygisk_il2cppdumper/targets.txt` with **one package name per line**, for example:

```text
com.example.gameone
com.example.gametwo
```

Open either listed app to dump it. Each app runs its own dump and writes to its own `/data/user/0/PACKAGE/files/dump.cs`; the module does not launch apps for you. The file replaces the build's default selection, rather than adding to it. Delete `targets.txt` to use the package entered in CI again; an empty file intentionally selects no apps.

The helper creates or replaces the list and sets the correct permissions and SELinux label. Replace `DEVICE` with your ADB device ID and the example packages with your apps:

```sh
python scripts/set_targets.py --serial DEVICE com.example.gameone com.example.gametwo
```

After changing the list, force-stop and relaunch the selected apps. No reboot is needed for a target-list change. Module upgrades preserve the list, so it continues to override the package in a newly installed ZIP.

Entries match exact process names. `com.example.gameone:worker` selects one secondary process; `com.example.gameone:*` includes the package's main and secondary processes. It cannot match `com.example.gameone2`. Secondary processes use separate output filenames. Blank/comment lines are ignored. Use UTF-8 text and keep the file at most 4 KB.

A direct `adb push` into the module directory can leave an `adb_data_file` label that Zygisk cannot read. The helper copies the label from `module.prop`; it does not change SELinux policy.

</details>

<details>
<summary>ADB installation and upgrades</summary>

Install from ADB on an explicitly selected device:

```sh
adb -s DEVICE push out/zygisk.zip /data/local/tmp/il2cppdumper.zip
adb -s DEVICE shell su -c 'magisk --install-module /data/local/tmp/il2cppdumper.zip'
adb -s DEVICE reboot
```

On KernelSU, use its module installer instead of the Magisk command:

```sh
adb -s DEVICE shell su -c '/data/adb/ksu/bin/ksud module install /data/local/tmp/il2cppdumper.zip'
```

Version 1.5 removes the module's optional unmount request. Upgrades preserve `targets.txt` and `verbose`, and remove an obsolete `unmount` flag. Provider-level denylist/unmount settings still belong to your root manager. Apps that reject the device or instrumentation environment can still exit before dumping; removing the option does not fix those app-side restrictions.

A module binary update requires a reboot. Never replace just one ABI in a module using native-bridge translation.

</details>

<details>
<summary>No dump? Troubleshooting and logs</summary>

The default output is `<app_data_dir>/files/dump.cs`, usually `/data/user/0/PACKAGE/files/dump.cs`. Secondary processes use `dump-PROCESS_SUFFIX.cs`. Work-profile/user directories come from Zygisk and are not hard-coded.

A completed dump atomically replaces the previous file. An initialization, validation, or I/O failure preserves the previous dump. A killed process can leave a hidden `.dump.cs.PID.N.tmp` file; it is not a completed dump.

```sh
adb -s DEVICE logcat -v threadtime 'Il2CppDumper:V' 'Unity:I' 'CRASH:E' '*:S'
python scripts/pull_dump.py --serial DEVICE \
  --source /data/user/0/PACKAGE/files/dump.cs --output dump.cs
```

The collection helper verifies SHA-256 and preserves an existing local output if transfer fails; it avoids newline conversion in root shells.

Create `/data/adb/modules/zygisk_il2cppdumper/verbose` to log per-image progress on the next launch. Remove it to return to normal logging. Logs identify the process, ABI, API level, page size, ELF load bias, resolution strategy, readiness stage, metadata header/source when visible, method-layout calibration, counts, output path, elapsed time, and failure reason. `stage=complete` confirms a checked, published file.

If there are no target logs, check the exact installed package/process name, enabled Zygisk, module status, denylist/configuration, and whether the app actually launched. Headless AVDs can reject Monkey's physical-key defaults; use `am start -n PACKAGE/ACTIVITY` after resolving the launcher with `cmd package resolve-activity --brief PACKAGE`.

If initialization times out, include the stage and readiness diagnostic. ARM64 uses bounded instruction profiles to read runtime readiness globals without calling APIs while they are uninitialized. Unrecognized profiles fail explicitly. Other ABIs currently use corlib readiness plus a settling interval; this is a heuristic and is not equivalent to universal runtime support.

If required APIs cannot be resolved, dynamic and applicable file-symbol fallbacks are reported. Fully stripped/renamed APIs, erased unregistered ELF headers, inaccessible mappings, or custom runtime object layouts may remain unsupported. The module does not guess executable addresses or suppress process-wide faults.

</details>

<details>
<summary>Requirements and supported devices</summary>

- Android 6/API 23 or newer at the native ABI level. Actual runtime coverage is listed in the engineering report; compilation alone is not a compatibility claim.
- Magisk 24+ with Zygisk enabled, or a compatible Zygisk implementation. API 2 is deliberately retained for older Magisk compatibility. Tested manager versions are listed in the report.
- `arm64-v8a`, `armeabi-v7a`, `x86`, and `x86_64` module payloads are built. Native-bridge translation is best effort and has additional vendor restrictions.
- 4 KB and 16 KB native page sizes are supported by the build and address calculations.

</details>

<details>
<summary>Developer tests and compatibility work</summary>

```sh
. .venv/bin/activate
cmake -S . -B build/host -G Ninja -DDUMPER_SANITIZERS=ON -DCMAKE_BUILD_TYPE=Debug
cmake --build build/host
ctest --test-dir build/host --output-on-failure
python scripts/check_format.py
python -O -m unittest discover -s tests -p 'test_*.py' -v
./gradlew :module:assembleDebug :module:assembleRelease :module:lint --warning-mode=fail
python scripts/verify_module.py out/zygisk.zip --expect-package com.game.packagename \
  --readelf "$ANDROID_HOME/ndk/30.0.16248370/toolchains/llvm/prebuilt/linux-x86_64/bin/llvm-readelf"
```

Use `darwin-x86_64` instead of `linux-x86_64` for the NDK tool directory on macOS (including Apple Silicon). Native tests run on POSIX hosts. Android builds also work independently of the host test project.

Build and run synthetic Android integration tests, without requiring games or root:

```sh
cmake -S . -B build/android -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$ANDROID_HOME/ndk/30.0.16248370/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-23 -DANDROID_STL=c++_static \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build/android
python scripts/test_device.py --serial DEVICE --build-dir build/android
```

Use `x86_64` when building tests for an x86_64 emulator. These fixtures exercise the real resolver/dumper against a synthetic runtime, including shifted layouts, legacy reflection, file-only capability groups, map discovery, malformed counts, changing assembly arrays, missing APIs, timeout, and atomic output failures. Exact recovered method RVAs and concurrent fallback readers are checked. They do not claim to substitute for live Unity/Zygisk testing.

For a newly encountered variation, first establish the failing stage, preserve a private runtime baseline, and add a minimal synthetic regression. Prefer runtime APIs over copying private Unity structs. Keep new instruction/layout profiles bounded and centralized in `core/runtime_layout.*`; add negative and overflow tests. See [architecture and compatibility guidance](docs/ARCHITECTURE.md).

For a longer deterministic ELF stress run, execute `build/host/elf_tests --stress` (200,000 mutations). Linux CI also runs 32-bit host tests, including a forced `/proc/self/mem` read above 2 GiB.

Pushes and pull requests run full validation: all four ABIs in Debug/Release, sanitizers, formatting, Android lint, archive checks, and Android 17 x86_64 synthetic runtime tests. Manual runs normally build Release and verify the installable ZIP; maintainers can select **full_validation** to run the full suite. Every action is pinned to a reviewed release commit. Proprietary application binaries, dumps, device records, and signing secrets must stay out of Git and CI artifacts.

</details>
