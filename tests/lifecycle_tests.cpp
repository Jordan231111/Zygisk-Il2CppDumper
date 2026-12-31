// Synthetic callback and ownership checks. No provider, payload or application.
// API 2's argument aggregate has a deleted default constructor. Compile this
// fixture only as C++17 to initialize its public references without ABI casts.
#include "core/bridge_request.h"
#include "hack.h"
#include "zygisk.hpp"
#include <cerrno>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <pthread.h>
#include <unistd.h>

namespace {
#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            std::fprintf(stderr, "lifecycle check failed at %d: %s\n", __LINE__, #x);              \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)
using namespace zygisk;
internal::module_abi* callbacks{};
std::string directory, log_text;
int unloads{}, references{}, starts{}, discoveries{}, last_fd = -1;
bool fail_start{};
std::unique_ptr<dumper::WorkerContext> queued;
void* (*entry)(void*){};
struct Request {
    uint32_t magic;
    const char* path;
    const char* process;
    uint32_t seconds;
    uint32_t verbose;
};
} // namespace

// Exercise the production scheduling code, without a real asynchronous
// worker or a dependency on what else may be loaded on the device.
extern "C" int __wrap_pthread_create(pthread_t*, const pthread_attr_t* attr,
                                     void* (*function)(void*), void* argument) {
    int state{};
    CHECK(pthread_attr_getdetachstate(attr, &state) == 0 && state == PTHREAD_CREATE_DETACHED);
    ++starts;
    if (fail_start)
        return EAGAIN;
    CHECK(!queued);
    entry = function;
    queued.reset(static_cast<dumper::WorkerContext*>(argument));
    return 0;
}
extern "C" int __wrap___android_log_print(int, const char*, const char* format, ...) {
    char buffer[512];
    va_list args;
    va_start(args, format);
    int count = std::vsnprintf(buffer, sizeof(buffer), format, args);
    va_end(args);
    log_text += buffer;
    return count;
}
namespace dumper {
void* discover_il2cpp(bool, bool, bool) {
    ++discoveries;
    return nullptr;
}
bool dump_runtime(void*, const std::string&, const DumpOptions&, Outcome*) { std::abort(); }
} // namespace dumper

int main() {
    auto pattern = (std::filesystem::temp_directory_path() / "lifecycle-XXXXXX").string();
    CHECK(mkdtemp(pattern.data()));
    directory = pattern;
    std::filesystem::create_directory(directory + "/files");
    std::ofstream(directory + "/files/dump.cs") << "previous";
    internal::api_table api{};
    api.registerModule = [](internal::api_table*, internal::module_abi* module) {
        callbacks = module;
        return true;
    };
    api.setOption = [](void*, Option option) {
        CHECK(option == Option::DLCLOSE_MODULE_LIBRARY);
        ++unloads;
    };
    api.getModuleDir = [](void*) {
        last_fd = open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        return last_fd;
    };
    JNINativeInterface jni{};
    jni.GetStringUTFChars = [](JNIEnv*, jstring value, jboolean*) {
        ++references;
        return reinterpret_cast<const char*>(value);
    };
    jni.ReleaseStringUTFChars = [](JNIEnv*, jstring, const char*) { --references; };
    jni.GetJavaVM = [](JNIEnv*, JavaVM**) -> jint { return JNI_ERR; };
    JNIEnv env{&jni};
    zygisk_module_entry(&api, &env);
    CHECK(callbacks && callbacks->api_version == ZYGISK_API_VERSION);
    auto* self = callbacks->_this;
    callbacks->preServerSpecialize(self, nullptr);
    callbacks->preAppSpecialize(self, nullptr);
    callbacks->postAppSpecialize(self, nullptr);
    CHECK(unloads == 2 && !starts);
    jint zero{};
    jintArray groups{};
    jstring empty{};
    char app[] = "test.il2cpp.fixture";
    jstring name = reinterpret_cast<jstring>(app);
    jstring data = reinterpret_cast<jstring>(directory.data());
    AppSpecializeArgs args{zero, zero,    groups,  zero,    zero,    empty,   name,   empty,
                           data, nullptr, nullptr, nullptr, nullptr, nullptr, nullptr};
    auto specialize = [&] {
        callbacks->preAppSpecialize(self, &args);
        CHECK(references == 0 && last_fd >= 0 && fcntl(last_fd, F_GETFD) == -1 && errno == EBADF);
        callbacks->postAppSpecialize(self, &args);
    };
    std::ofstream(directory + "/targets.txt").close();
    specialize();
    CHECK(unloads == 3 && !starts);
    std::ofstream(directory + "/targets.txt") << app << '\n';
    std::ofstream(directory + "/verbose").close();
    fail_start = true;
    specialize();
    CHECK(starts == 1 && !queued &&
          log_text.find("stage=worker fatal=thread-create-failed") != std::string::npos);
    fail_start = false;
    specialize();
    CHECK(starts == 2 && queued && queued->options.process == app && queued->options.verbose);
    CHECK(queued->data_directory == directory && queued->vm == nullptr &&
          queued->bridge_payload.empty());
    callbacks->postAppSpecialize(self, &args);
    CHECK(starts == 2);
    queued->options.timeout_seconds = 0;
    CHECK(entry(queued.release()) == nullptr && discoveries == 1);
    CHECK(log_text.find("stage=discover fatal=library-timeout") != std::string::npos);
    CHECK(!dumper::start_worker(nullptr));
    CHECK(JNI_OnLoad(nullptr, nullptr) == JNI_VERSION_1_6);
    Request request{0, directory.c_str(), app, 1, 0};
    CHECK(JNI_OnLoad(nullptr, &request) == JNI_ERR);
    request.magic = 0x494c3244;
    request.seconds = 601;
    CHECK(JNI_OnLoad(nullptr, &request) == JNI_ERR);
    request.seconds = 1;
    request.verbose = 2;
    CHECK(JNI_OnLoad(nullptr, &request) == JNI_ERR && starts == 2);
    request.verbose = 1;
    fail_start = true;
    CHECK(JNI_OnLoad(nullptr, &request) == JNI_ERR && starts == 3 && !queued);
    fail_start = false;
    CHECK(JNI_OnLoad(nullptr, &request) == JNI_VERSION_1_6 && starts == 4 && queued);
    CHECK(queued->options.translated && queued->options.verbose && queued->options.process == app &&
          queued->data_directory == directory && queued->options.timeout_seconds == 1);
    queued.reset();
    dumper::BridgeRequest v2{dumper::kBridgeMagic,
                             sizeof(dumper::BridgeRequest),
                             directory.c_str(),
                             app,
                             1,
                             dumper::kBridgeStructured | dumper::kBridgeVerbose};
    CHECK(JNI_OnLoad(nullptr, &v2) == JNI_VERSION_1_6 && queued && queued->options.structured &&
          queued->options.verbose && queued->options.translated);
    queued.reset();
    v2.bytes = 0;
    CHECK(JNI_OnLoad(nullptr, &v2) == JNI_ERR && !queued);
    v2.bytes = sizeof(v2);
    v2.flags = 4;
    CHECK(JNI_OnLoad(nullptr, &v2) == JNI_ERR && !queued);

    std::string content;
    std::ifstream(directory + "/files/dump.cs") >> content;
    CHECK(content == "previous");
    std::filesystem::remove_all(directory);
    std::puts(
        "Synthetic callbacks, worker failure, discovery timeout and JNI request checks passed");
}
