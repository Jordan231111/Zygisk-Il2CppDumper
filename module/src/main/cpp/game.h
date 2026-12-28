//
// Created by Perfare on 2020/7/4.
//

#ifndef ZYGISK_IL2CPPDUMPER_GAME_H
#define ZYGISK_IL2CPPDUMPER_GAME_H

#ifndef GAME_PACKAGE_NAME
#define GAME_PACKAGE_NAME "com.game.packagename"
#endif

// Keep the exact build target available for ZIP verification even when Clang
// folds a short package name into immediate instructions.
[[gnu::used, gnu::retain]] inline constexpr char kTargetRecord[] =
    "zygisk_il2cppdumper.target=" GAME_PACKAGE_NAME;
inline constexpr const char* GamePackageName =
    &kTargetRecord[sizeof(kTargetRecord) - sizeof(GAME_PACKAGE_NAME)];

#endif // ZYGISK_IL2CPPDUMPER_GAME_H
