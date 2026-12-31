// Persistent allocation failures exercise constructor and destructor ownership.
#include "core/output.h"
#include "report/bundle.h"
#include <cstdio>
#include <cstdlib>
#include <dirent.h>
#include <filesystem>
#include <fstream>
#include <new>
#include <unistd.h>

static long remaining = -1;
void* operator new(size_t size) {
    if (remaining == 0)
        throw std::bad_alloc();
    if (remaining > 0)
        --remaining;
    if (void* memory = std::malloc(size ? size : 1))
        return memory;
    throw std::bad_alloc();
}
void* operator new[](size_t size) { return ::operator new(size); }
void operator delete(void* memory) noexcept { std::free(memory); }
void operator delete[](void* memory) noexcept { std::free(memory); }
void operator delete(void* memory, size_t) noexcept { std::free(memory); }
void operator delete[](void* memory, size_t) noexcept { std::free(memory); }

#define CHECK(condition)                                                                           \
    do {                                                                                           \
        if (!(condition)) {                                                                        \
            std::fprintf(stderr, "exception test line %d: %s\n", __LINE__, #condition);            \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)

int descriptors() {
    auto* directory = opendir("/proc/self/fd");
    if (!directory)
        directory = opendir("/dev/fd");
    CHECK(directory);
    int count = 0;
    while (readdir(directory))
        ++count;
    closedir(directory);
    return count;
}
std::string read(const std::filesystem::path& path) {
    std::ifstream input(path);
    return std::string(std::istreambuf_iterator<char>(input), {});
}
int main() {
    auto directory = (std::filesystem::temp_directory_path() / "exceptions-XXXXXX").string();
    CHECK(mkdtemp(directory.data()));
    const std::filesystem::path root(directory);
    const std::string filename(128, 'x');
    const auto first = root / ("." + filename + "." + std::to_string(getpid()) + ".0.tmp");
    const auto second = root / ("." + filename + "." + std::to_string(getpid()) + ".1.tmp");
    std::ofstream(first) << "another writer";
    std::ofstream(second) << "another writer too";
    std::ofstream(root / filename) << "previous";
    size_t output_failures = 0, report_failures = 0, reports = 0;
    for (long limit = 0; limit < 128; ++limit) {
        const auto previous = read(root / filename);
        const int before = descriptors();
        std::string name = filename;
        bool published = false;
        remaining = limit;
        try {
            dumper::AtomicOutput output(directory, std::move(name));
            if (!output.good() || !output.write("new output")) {
                remaining = -1;
                CHECK(false);
            }
            published = output.commit();
        } catch (const std::bad_alloc&) {
            ++output_failures;
        }
        remaining = -1;
        CHECK(descriptors() == before);
        CHECK(read(first) == "another writer" && read(second) == "another writer too");
        CHECK(read(root / filename) == (published ? "new output" : previous));
        CHECK(std::distance(std::filesystem::directory_iterator(root),
                            std::filesystem::directory_iterator{}) == 3);
    }
    using namespace dumper::report;
    Declaration assembly, type;
    assembly.kind = "assembly";
    assembly.id = "a0";
    assembly.name = "Fixture.dll";
    assembly.key = Identity("", "assembly", assembly.name).key();
    type.kind = "type";
    type.id = "t0";
    type.owner = assembly.id;
    type.owner_key = assembly.key;
    type.name = type.raw_name = "Example";
    Identity key(assembly.key, "type", type.raw_name);
    key.add("");
    key.add("");
    type.key = key.key();
    dumper::format::Totals counts;
    counts.classes = 1;
    for (long limit = 0; limit < 160; ++limit) {
        const int before = descriptors();
        bool published = false;
        remaining = limit;
        try {
            Bundle report(directory, "fixture.app");
            if (!report.good() || !report.declaration(assembly) || !report.declaration(type) ||
                !report.csharp("class Example {}\n")) {
                remaining = -1;
                CHECK(false);
            }
            published = report.publish(counts);
        } catch (const std::bad_alloc&) {
            ++report_failures;
        }
        remaining = -1;
        CHECK(descriptors() == before);
        reports += published;
        size_t observed = 0;
        if (std::filesystem::exists(root / "reports")) {
            for (const auto& entry : std::filesystem::directory_iterator(root / "reports")) {
                CHECK(entry.path().filename().string().starts_with("run-"));
                CHECK(std::filesystem::is_regular_file(entry.path() / "manifest.json"));
                ++observed;
            }
        }
        CHECK(observed == reports);
    }
    CHECK(output_failures > 0 && report_failures > 0 && reports > 0);
    std::filesystem::remove_all(root);
    std::printf("allocation failure checks passed: output=%zu report=%zu published=%zu\n",
                output_failures, report_failures, reports);
}
