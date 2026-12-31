#include <cstdlib>
#include <dlfcn.h>
#include <jni.h>
#include <string>

#ifndef __aarch64__
#error "This probe must contain ARM64 code only"
#endif
int exercise_runtime(int argc, char** argv, bool translated);

extern "C" JNIEXPORT jint JNICALL Java_org_example_declarationfixture_Fixture_exercise(
    JNIEnv* env, jclass, jstring directory, jboolean guest) {
    const auto* path = env->GetStringUTFChars(directory, nullptr);
    if (!path)
        return -1;
    const int status = setenv("TMPDIR", path, 1);
    env->ReleaseStringUTFChars(directory, path);
    if (status != 0)
        return -1;
    char test[] = "fixture", library[] = "libil2cpp.so", structured[] = "--structured";
    for (int mode : {0, 6, 9, 10, 22}) {
        auto id = std::to_string(mode);
        char* args[]{test, library, id.data(), nullptr};
        if (exercise_runtime(3, args, guest == JNI_TRUE) != 0)
            return mode + 1;
        char* report_args[]{test, library, id.data(), structured, nullptr};
        if (exercise_runtime(4, report_args, guest == JNI_TRUE) != 0)
            return mode + 101;
    }
    return 0;
}

// Keep the synthetic runtime loaded while the installed module independently
// discovers and enumerates it. This entry point never calls the dumper.
extern "C" JNIEXPORT jboolean JNICALL Java_org_example_declarationfixture_Fixture_prepare(JNIEnv*,
                                                                                          jclass) {
    static void* library = dlopen("libil2cpp.so", RTLD_NOW);
    if (!library)
        return JNI_FALSE;
    auto configure = reinterpret_cast<void (*)(int)>(dlsym(library, "fixture_configure"));
    if (!configure)
        return JNI_FALSE;
    configure(0);
    return JNI_TRUE;
}
