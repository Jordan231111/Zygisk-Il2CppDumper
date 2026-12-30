# Zygisk-Il2CppDumper

[English](README.md) | **简体中文**

本 Zygisk 模块用于在授权范围内对 Unity IL2CPP 应用进行运行时分析。它可导出类型信息、成员声明和可获取的原生方法地址，供调试、互操作性测试和逆向工程研究使用。

**需要已获取 Root 权限的 Android 设备和正常工作的 Zygisk 实现**，如 Magisk 或 KernelSU、APatch 上的兼容实现。`dump.cs` 的内容取决于应用在运行时提供的信息。模块无法还原原始 C# 源代码。

1.5.1 版新增构建来源记录和报告状态。详见[构建验证与报告字段说明](docs/CORRECTNESS.md)。本地 Release 构建会生成 `out/zygisk-release.json`，使用旧压缩包前请核对版本、提交和摘要。

## 使用步骤

1. **Fork 本仓库**，然后在你的 Fork 中打开 **Actions → Build and test → Run workflow**。如果 GitHub 提示，请先启用 workflows。
2. 选择要构建的分支，输入应用的**包名**（例如 `com.example.game`），然后运行工作流。
3. 打开成功的运行记录，从 artifacts 中下载 **`zygisk.zip`**。
4. 在 Root 管理器的**模块 → 从本地安装**中选择 `zygisk.zip`，然后**重启设备**。
5. **打开目标应用**，等待导出完成。
6. 使用有 **Root 权限的文件管理器**，从以下位置复制 `dump.cs`：

   ```text
   /data/user/0/PACKAGE/files/dump.cs
   ```

   将 `PACKAGE` 替换为第 2 步中输入的包名。

已有模块 ZIP？请直接从第 4 步开始。**升级会保留已有的 `targets.txt`。** 即使文件为空，它也会覆盖在 Actions 中输入的包名。

1.5 版已移除取消模块挂载的选项。此前在 Android 17 ARM64 上依赖该选项的应用尚未在相同环境下用 1.5 版复测。详见[已测试的环境与已知限制](docs/REVIEW_2026-12.md)以及[以往的应用测试结果](docs/FINAL_REVIEW.md)。[报告问题](https://github.com/Jordan231111/Zygisk-Il2CppDumper/issues)。

---

<details>
<summary>本地构建（不使用 GitHub Actions）</summary>

需要 JDK 25 LTS、Python 3.11+ 和 Android SDK 工具。JDK 21 也可以构建本项目。Gradle 由带校验和验证的 wrapper 提供。

```sh
git clone --branch master --recurse-submodules https://github.com/Jordan231111/Zygisk-Il2CppDumper.git
cd Zygisk-Il2CppDumper

android sdk install platforms/android-37.2
android sdk install build-tools/37.0.0
android sdk install ndk/30.0.16248370

python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
# 如有需要，请将 ANDROID_HOME 指向你的 SDK 目录，将 JAVA_HOME 指向你的 JDK。
./gradlew :module:assembleRelease '-PtargetPackage=com.example.authorizedapp'
```

固定版本构建使用 AGP 9.5.3、Gradle 9.9.4、NDK r30、CMake 4.5.2 和 Ninja 1.13.2。请激活虚拟环境，以便 AGP 能在 `PATH` 中找到 CMake/Ninja。KGP 2.5.0 仅用于修正 AGP 构建插件与 Gradle 9.9 的兼容性；模块仍禁用 Kotlin。

Windows 用户请使用 `.venv\Scripts\python.exe` 和 `gradlew.bat`，将整个 `'-PtargetPackage=com.example.authorizedapp'` 参数用引号括起，并将 `.venv\Scripts` 加入当前 shell 的 `PATH`。运行以下命令，将输出的 `cmake.dir` 行加入被 Git 忽略的 `local.properties`，保留现有 `sdk.dir`：

```powershell
.\.venv\Scripts\python.exe -c "import cmake, pathlib; print('cmake.dir=' + pathlib.Path(cmake.CMAKE_BIN_DIR).parent.as_posix())"
```

这可避免 AGP 将 Windows pip 启动器误识别为不存在的 `.venv/bin/cmake.exe`。设置 `ANDROID_HOME` 和 `JAVA_HOME` 指向 SDK 与 JDK。

输出为 `out/zygisk-il2cppdumper-v1.5.1-release.zip`，`:module:assembleDebug` 则对应 Debug 版 ZIP。这些都是 Magisk 模块，不是 APK。Release 和 Debug 都会隔离各自的 C++ 符号并静态链接 C++ 运行时。Debug 在 AGP 打包剥离步骤之前保留原生调试信息；未剥离的二进制文件位于 `module/build/intermediates/cxx/` 下。

Release 构建还会生成 `out/zygisk.zip`，它是带版本号的 Release 模块的字节一致副本。两种支持的构建方式使用同一个 Gradle 打包任务：

- **本地：**运行上面的 Release 命令，然后安装 `out/zygisk.zip`。
- **GitHub Actions：**按本页顶部的步骤操作。手动运行默认构建 Release ZIP。普通下载保持 **full_validation** 未勾选即可。每次成功运行只发布 `zygisk.zip`；诊断详情保留在工作流日志中。

该库没有 Java/Kotlin/AndroidX 运行时依赖。编译 SDK 为 37.2；原生 Zygisk 模块会继承目标应用的 Android 行为，无法改变应用自身的 target SDK。

</details>

<details>
<summary>多应用或更换目标（可选 targets.txt）</summary>

**可选：**一个已安装的模块可以为多个应用导出 dump。你也可以在不重新构建、不重装模块的情况下更换目标。

没有目标文件时，模块沿用之前的方式：使用 GitHub Actions 中输入的单个包名，或 `-PtargetPackage` 传入的包名。若要覆盖该默认值，请创建 `/data/adb/modules/zygisk_il2cppdumper/targets.txt`，**每行填写一个包名**，例如：

```text
com.example.gameone
com.example.gametwo
```

打开其中任意一个应用即可导出。每个应用都会执行各自的导出，并写入各自的 `/data/user/0/PACKAGE/files/dump.cs`；模块不会替你启动应用。该文件会替换构建时的默认选择，而不是追加。删除 `targets.txt` 即可恢复使用 CI 中输入的包名；空文件表示有意不选择任何应用。

辅助脚本会创建或替换该列表，将文件权限设为 `0644`，并从 `module.prop` 复制 SELinux 标签。请将 `DEVICE` 替换为你的 ADB 设备 ID，并将示例包名替换为你的应用包名。

```sh
python scripts/set_targets.py --serial DEVICE com.example.gameone com.example.gametwo
```

修改列表后，强制停止并重新启动所选应用即可。仅改目标列表不需要重启。模块升级会保留该列表，因此它会继续覆盖新安装 ZIP 中的包名。

条目精确匹配进程名。`com.example.gameone:worker` 只选择一个辅助进程。`com.example.gameone:*` 包含主进程和名称以 `com.example.gameone:` 开头的进程。它不会匹配 `com.example.gameone2`。空行和注释行会被忽略。请使用 UTF-8 文本，文件大小不得超过 4 KB。

只有在能打开模块目录并确认 `targets.txt` 不存在时，模块才使用构建时的默认包名。若目录不可访问、文件类型不正确、文件超过 4,096 字节或读取不完整，模块会跳过本次选择并记录 `target-selection-unavailable`。直接 `adb push` 到模块目录可能会导致 SELinux 标签不正确，文件无法读取。

</details>

<details>
<summary>ADB 安装与升级</summary>

在明确选定的设备上通过 ADB 安装：

```sh
adb -s DEVICE push out/zygisk.zip /data/local/tmp/il2cppdumper.zip
adb -s DEVICE shell su -c 'magisk --install-module /data/local/tmp/il2cppdumper.zip'
adb -s DEVICE reboot
```

KernelSU 用户请用其模块安装器替换 Magisk 安装命令：

```sh
adb -s DEVICE shell su -c '/data/adb/ksu/bin/ksud module install /data/local/tmp/il2cppdumper.zip'
```

从 1.5 版起，本模块不再请求 Zygisk 在目标进程中取消模块挂载。升级会保留 `targets.txt` 和 `verbose`，并清理旧的 `unmount` 标志。Zygisk 实现自身的排除列表和挂载设置仍由 Root 管理器控制。应用若不支持当前设备或插桩环境，仍可能在导出前退出。

更新模块二进制文件需要重启。切勿在依赖 native-bridge 转译的模块中只替换其中一个 ABI。

</details>

<details>
<summary>没有生成 dump？排错与日志</summary>

默认输出为 `<app_data_dir>/files/dump.cs`，通常是 `/data/user/0/PACKAGE/files/dump.cs`。Zygisk 提供当前用户或工作资料对应的应用数据目录。辅助进程文件名保留字母、数字、点、连字符和下划线，后缀中的其他字节使用百分号编码。例如，`:worker.1` 和 `:worker_1` 现在分别写入 `dump-worker.1.cs` 和 `dump-worker_1.cs`。如果此前的后缀含标点符号，请查看当前日志中的新路径。

一次完整的导出会原子替换上一次的文件。初始化、校验或 I/O 失败时会保留上一次的 dump。如果没有导出任何类，也会保留旧文件并记录 `fatal=no-classes`。进程被杀死可能会留下隐藏的 `.dump.cs.PID.N.tmp` 文件。

```sh
adb -s DEVICE logcat -v threadtime 'Il2CppDumper:V' 'Unity:I' 'CRASH:E' '*:S'
python scripts/pull_dump.py --serial DEVICE \
  --source /data/user/0/PACKAGE/files/dump.cs --output dump.cs
```

本地文件校验和替换成功后，远端清理失败会单独显示警告，退出码仍为零。收集辅助脚本要求源文件是非空的普通文件。脚本会保留原有换行符，校验 SHA-256，只有验证通过才会替换已有的本地文件。

创建 `/data/adb/modules/zygisk_il2cppdumper/verbose` 可在下次启动时记录每个镜像的进度。删除它即可恢复普通日志。与当前进程和输出路径对应的 `stage=complete` 日志表示文件已写入目标位置。请查阅文件末尾的 `// Report:` 注释，分别检查记录总数、缺失的绝对和相对地址以及修复过的名称。即使导出完成，仍可能缺少部分方法地址或类型信息。

如果完全没有目标日志，请检查实际安装的包名/进程名、Zygisk 是否启用、模块状态、denylist/配置，以及应用是否真正启动过。无头 AVD 可能拒绝 Monkey 默认的物理按键；请先用 `cmd package resolve-activity --brief PACKAGE` 查出启动 Activity，再用 `am start -n PACKAGE/ACTIVITY` 启动。

如果初始化超时，请附上阶段和就绪诊断信息。ARM64 会检查已知的初始化模式。其他 ABI 在 corlib 可用后会短暂等待。遇到不熟悉的运行时，这些检查可能超时或误判就绪状态。

如果必需 API 无法解析，动态查找和适用的文件符号回退都会上报。完全剥离/改名的 API、被擦除的未注册 ELF 头、无法访问的映射或自定义运行时对象布局仍可能不受支持。模块不会猜测可执行地址，也不会压制进程级错误。

</details>

<details>
<summary>运行环境与支持的设备</summary>

- 原生 ABI 层面要求 Android 6/API 23 或更高。实际运行时覆盖范围见工程报告；仅编译通过不代表兼容性声明。
- 需要 Magisk 24+ 并启用 Zygisk，或兼容的 Zygisk 实现。出于旧版 Magisk 兼容考虑，有意保留 API 2。已测试的管理器版本见报告。
- 会构建 `arm64-v8a`、`armeabi-v7a`、`x86` 和 `x86_64` 四种模块载荷。Native-bridge 转译仅为尽力支持，且有额外的厂商限制。
- ZIP 校验脚本会检查 64 位库是否按 16 KB 对齐。12 月的 MuMu 测试使用了 4 KB 内存页。此前使用 16 KB 内存页的运行时测试见[9 月的报告](docs/FINAL_REVIEW.md#architecture-and-stress-coverage)。

</details>

<details>
<summary>开发者测试与兼容性工作</summary>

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

macOS（含 Apple Silicon）请把 NDK 工具目录中的 `linux-x86_64` 换成 `darwin-x86_64`。原生测试在 POSIX 主机上运行。Android 构建不依赖主机测试工程，也可独立工作。

构建并运行合成 Android 集成测试，无需游戏或 root：

```sh
cmake -S . -B build/android -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$ANDROID_HOME/ndk/30.0.16248370/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-23 -DANDROID_STL=c++_static \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build/android
python scripts/test_device.py --serial DEVICE --build-dir build/android
```

为 x86_64 模拟器构建测试时请使用 `x86_64`。这些用例用合成运行时检验真实的解析器/导出器，包括偏移布局、旧版反射、纯文件能力组、映射发现、异常计数、变化的程序集数组、缺失 API、超时和原子输出失败。会校验精确恢复的方法 RVA 和并发回退读取器。它们不能替代真机 Unity/Zygisk 测试。

遇到新的变种时，请先确定失败阶段，保留私有的运行时基线，并补充最小合成回归用例。优先使用运行时 API，而不是复制私有的 Unity 结构体。新增指令/布局模式要带边界并集中放在 `core/runtime_layout.*` 中，同时补充负向和溢出测试。详见[架构与兼容性说明](docs/ARCHITECTURE.md)。

如需更长时间的确定性 ELF 压力测试，可执行 `build/host/elf_tests --stress`（200,000 次变异）。Linux CI 还会运行 32 位主机测试，包括在 2 GiB 以上强制走 `/proc/self/mem` 读取。

推送和 Pull Request 会运行完整验证：四个 ABI 的 Debug/Release、sanitizer、格式检查、Android lint、归档检查和 Android 17 x86_64 合成运行时测试。手动运行默认构建 Release 并校验可安装 ZIP；维护者可勾选 **full_validation** 运行完整套件。每个 Action 都固定到已审核的发布提交。专有应用二进制文件、dump、设备记录和签名密钥不得进入 Git 和 CI 产物。

</details>
