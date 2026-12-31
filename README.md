# Zygisk-Il2CppDumper

**English** | [简体中文](README.zh-CN.md)

A Zygisk module for authorized runtime analysis of Unity IL2CPP applications. Exports type information, member declarations, and available native method addresses for debugging, interoperability, and reverse engineering research.

**Requires a rooted Android device and a working Zygisk provider** such as Magisk or a compatible implementation on KernelSU or APatch. The contents of `dump.cs` depend on what the running app exposes. The module does not recover the original C# source code.

Version 1.5.2 preserves the declaration contract and closes output resources when allocation fails. Build provenance and the final report status remain available. See [how to verify a build and read the counters](docs/CORRECTNESS.md) for the updated declaration, escaping and cleanup rules.

## How to use

1. **Fork this repository**, then open **Actions → Build and test → Run workflow** in your fork. Enable workflows if GitHub asks.
2. Choose the branch you want to build, enter the app's **package name** (for example, `com.example.game`) and run the workflow.
3. Open the successful run and download **`zygisk.zip`** from its artifacts.
4. In your root manager's **Modules → Install from storage**, select `zygisk.zip`, then **reboot**.
5. **Open the app** and allow the dump to finish.
6. Use a **root file manager** to copy `dump.cs` from:

   ```text
   /data/user/0/PACKAGE/files/dump.cs
   ```

   Replace `PACKAGE` with the package name entered in step 2.

Already have a module ZIP? Start at step 4. **Upgrading preserves any existing `targets.txt`.** It takes precedence over the package entered in Actions, even if the file is empty.

Version 1.5 removes the module's unmount option. The earlier Android 17 ARM64 tests that depended on it have no matching 1.5 retest. See the [tested configurations and limitations](docs/REVIEW_2026-12.md) and [earlier application results](docs/FINAL_REVIEW.md). [Report an issue](https://github.com/Jordan231111/Zygisk-Il2CppDumper/issues).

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

Outputs are `out/zygisk-il2cppdumper-v1.5.2-release.zip` and, for `:module:assembleDebug`, the corresponding Debug ZIP. These are modules, not APKs. Release and Debug both isolate their C++ symbols and statically link the C++ runtime. Debug retains native debugging information before AGP's packaging strip step; unstripped binaries are under `module/build/intermediates/cxx/`.

Release builds also produce `out/zygisk.zip`, a byte-identical copy of the versioned Release module. Local builds also write `out/zygisk-release.json`. Check it against the current commit before relying on an existing archive. Both build routes use the same packaging task.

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

The helper creates or replaces the list, sets its permissions to `0644`, and copies the SELinux label from `module.prop`. Replace `DEVICE` with your ADB device ID and the example packages with your apps.

```sh
python scripts/set_targets.py --serial DEVICE com.example.gameone com.example.gametwo
```

After changing the list, force-stop and relaunch the selected apps. No reboot is needed for a target-list change. Module upgrades preserve the list, so it continues to override the package in a newly installed ZIP.

Entries match exact process names. `com.example.gameone:worker` selects one secondary process. `com.example.gameone:*` includes the main process and processes with a `com.example.gameone:` prefix. It cannot match `com.example.gameone2`. Blank lines and comment lines are ignored. Use UTF-8 text and keep the file at most 4 KB.

The module uses the build default only when it can open its directory and confirm that `targets.txt` is absent. An inaccessible directory, an invalid file type, a file larger than 4,096 bytes or an incomplete read skips selection and logs `target-selection-unavailable`. A direct `adb push` into the module directory can leave an unreadable SELinux label.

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

The default output is `<app_data_dir>/files/dump.cs`, usually `/data/user/0/PACKAGE/files/dump.cs`. Zygisk supplies the app's data directory for the active user or work profile. Secondary process filenames keep letters, digits, dots, hyphens and underscores. Other suffix bytes use percent encoding. For example, `:worker.1` and `:worker_1` now write `dump-worker.1.cs` and `dump-worker_1.cs` separately. Check the current log for the new path if you previously used a suffix with punctuation.

A completed dump atomically replaces the previous file. Initialization, validation and I/O failures preserve the previous dump. An export with zero classes also leaves it untouched and logs `fatal=no-classes`. A killed process can leave a hidden `.dump.cs.PID.N.tmp` file.

```sh
adb -s DEVICE logcat -v threadtime 'Il2CppDumper:V' 'Unity:I' 'CRASH:E' '*:S'
python scripts/pull_dump.py --serial DEVICE \
  --source /data/user/0/PACKAGE/files/dump.cs --output dump.cs
```

A cleanup warning can follow a verified transfer. Check stderr even on success. The collection helper requires a nonempty regular file. It preserves line endings, verifies SHA-256 and replaces an existing local file only after the checks pass.

Create `/data/adb/modules/zygisk_il2cppdumper/verbose` to log per-image progress on the next launch. Remove it to return to normal logging. A `stage=complete` entry for the current process and output path confirms that the module published the file. Read the final `// Report:` comment for status, record totals, missing VA and RVA counts, and name repairs. A completed export can still have missing addresses or incomplete type information.

If there are no target logs, check the exact installed package/process name, enabled Zygisk, module status, denylist/configuration, and whether the app actually launched. Headless AVDs can reject Monkey's physical-key defaults; use `am start -n PACKAGE/ACTIVITY` after resolving the launcher with `cmd package resolve-activity --brief PACKAGE`.

If initialization times out, include the stage and readiness diagnostic. ARM64 checks for recognized initialization patterns. Other ABIs use corlib availability and a short delay. These checks can time out or misjudge readiness on an unfamiliar runtime.

If required APIs cannot be resolved, dynamic and applicable file-symbol fallbacks are reported. Fully stripped/renamed APIs, erased unregistered ELF headers, inaccessible mappings, or custom runtime object layouts may remain unsupported. The module does not guess executable addresses or suppress process-wide faults.

</details>

<details>
<summary>Requirements and supported devices</summary>

- Android 6/API 23 or newer at the native ABI level. Actual runtime coverage is listed in the engineering report; compilation alone is not a compatibility claim.
- Magisk 24+ with Zygisk enabled, or a compatible Zygisk implementation. API 2 is deliberately retained for older Magisk compatibility. Tested manager versions are listed in the report.
- `arm64-v8a`, `armeabi-v7a`, `x86`, and `x86_64` module payloads are built. Native-bridge translation is best effort and has additional vendor restrictions.
- The ZIP verifier checks 16 KB alignment for 64-bit libraries. The December MuMu tests ran on 4 KB pages. The [September report](docs/FINAL_REVIEW.md#architecture-and-stress-coverage) lists the earlier 16 KB runtime tests.

</details>

<details>
<summary>Developer tests and compatibility work</summary>

```sh
. .venv/bin/activate
cmake -S . -B build/host -G Ninja -DDUMPER_SANITIZERS=ON -DCMAKE_BUILD_TYPE=Debug
cmake --build build/host
ctest --test-dir build/host --output-on-failure
python scripts/check_format.py
python -W error -O -m unittest discover -s tests -p 'test_*.py' -v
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
