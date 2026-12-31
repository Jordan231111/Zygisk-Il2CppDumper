#include "core/binary.h"
#include "core/elf.h"
#include "core/maps.h"
#include "core/output.h"
#include "core/runtime_layout.h"
#include "core/target.h"
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdlib>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <string>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>

namespace {
size_t checks{};
#define CHECK(condition)                                                                           \
    do {                                                                                           \
        ++checks;                                                                                  \
        if (!(condition)) {                                                                        \
            std::cerr << "FAIL line " << __LINE__ << ": " #condition "\n";                         \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)
std::string read_file(const std::filesystem::path& file) {
    std::ifstream input(file);
    return std::string(std::istreambuf_iterator<char>(input), {});
}
} // namespace
int main(int argc, char** argv) {
    const bool require_high_address =
        argc == 2 && std::strcmp(argv[1], "--require-high-address") == 0;
    if (argc != 1 && !require_high_address)
        return 2;
#if !defined(__linux__) || UINTPTR_MAX != UINT32_MAX
    if (require_high_address) {
        std::cerr << "--require-high-address requires a 32-bit Linux/Android executable\n";
        return 2;
    }
#endif
    using namespace dumper;
    const auto maps =
        Maps::parse("1000-2000 r--p 00004000 fe:02 11 /data/app/a b/base.apk!lib.so (deleted)\n"
                    "2000-6000 r-xp 00008000 fe:02 11 /data/app/a b/base.apk!lib.so (deleted)\n"
                    "6000-7000 ---p 00000000 00:00 0\n"
                    "8000-c000 rw-s 00000000 00:00 0 [anon:metadata]\n");
    CHECK(maps.entries().size() == 4);
    CHECK(maps.entries()[0].file_offset == 0x4000);
    CHECK(maps.entries()[0].path == "/data/app/a b/base.apk!lib.so (deleted)");
    CHECK(maps.readable(0x1fff, 2));
    CHECK(!maps.readable(0x5fff, 2));
    CHECK(!maps.readable(0x7000, 1));
    CHECK(maps.executable(0x4000));
    CHECK(!maps.executable(0x1000));
    elf::Image guest;
    guest.machine = 183;
    guest.segments = {{elf::kLoad, elf::kRead | elf::kExecute, 0, 0x1000, 0x1800, 0x1800},
                      {elf::kLoad, elf::kRead, 0, 0x8000, 0x4000, 0x4000},
                      {elf::kLoad, elf::kExecute, 0, 0x6000, 0x1000, 0x1000}};
    CHECK(!executable_address(maps, guest, 0x1100, false));
    CHECK(executable_address(maps, guest, 0x1100, true));
    CHECK(executable_address(maps, guest, 0x2100, false));
    CHECK(
        !executable_address(maps, guest, 0x3000, true)); // Executable host page outside guest code.
    CHECK(!executable_address(maps, guest, 0x8100, true));    // Readable segment without PF_X.
    CHECK(!executable_address(maps, guest, 0x6100, true));    // Unreadable guest code.
    CHECK(!executable_address(maps, guest, 0x27fc, true, 8)); // Crosses the ELF segment end.
    CHECK(!executable_address(maps, guest, 0x1100, true, 0));
    guest.machine = 40;
    CHECK(executable_address(maps, guest, 0x1101, true)); // ARM Thumb bit.
    CHECK(maps.find(0xc000) == nullptr);
    for (auto text :
         {"", "bogus", "2000-1000 r-xp 0 00:00 0", "0-0 r-xp 0 00:00 0", "1-2 rwxp ? 00:00 0",
          "1-2 rwx! 0 00:00 0", "1-2 rwxp 0 invalid 0", "1-2 rwxp 0 00:00 x", "-1-2 rwxp 0 00:00 0",
          "10000000000000000-2 rwxp 0 00:00 0"})
        CHECK(!parse_mapping(text));
    CHECK(range_contains(1, 9, 8, 1));
    CHECK(!range_contains(1, 9, 8, 2));
    CHECK(!range_contains(1, 9, std::numeric_limits<uintptr_t>::max(), 4));
    CHECK(!range_contains(9, 1, 1, 0));
    CHECK(bounded(4, 4, 0));
    CHECK(!bounded(4, 3, 2));
    CHECK(!bounded(4, std::numeric_limits<size_t>::max(), 2));
    CHECK(!checked_add(std::numeric_limits<uintptr_t>::max(), 1));
    CHECK(checked_add(2, 3) == 5);
    for (auto value : {"com.example.app", "a.b", "com.Example_app2"})
        CHECK(valid_package(value));
    for (auto value :
         {"", ".a", "a.", "a..b", "com.2bad", "com.app;id", "com.a/b", "com.app:child"})
        CHECK(!valid_package(value));
    CHECK(matches_target("com.example.app", "com.example.app\n"));
    CHECK(!matches_target("com.example.app:child", "com.example.app"));
    CHECK(matches_target("com.example.app:child", "com.example.app:*"));
    CHECK(matches_target("com.example.app", "com.example.app:*"));
    CHECK(!matches_target("com.example.app2:child", "com.example.app:*"));
    CHECK(!matches_target("com.example.app:", "com.example.app:*"));
    CHECK(matches_target("com.example.app:child", "# comment\r\ncom.example.app:child\r\n"));
    CHECK(!matches_target("system_server", "system_server"));
    CHECK(!matches_target("com.example.app", std::string(4097, 'a')));
    CHECK(output_filename("com.example.app") == "dump.cs");
    CHECK(output_filename("com.example.app:worker_1") == "dump-worker_1.cs");
    CHECK(output_filename("com.example.app:worker.1") == "dump-worker.1.cs");
    CHECK(output_filename("com.example.app:worker/1").find('/') == std::string::npos);
    CHECK(output_filename("com.example.app:worker/1") !=
          output_filename("com.example.app:worker%2F1"));
    for (uint32_t version : {24U, 27U, 29U, 31U, 39U, 104U, 106U}) {
        const MetadataHeader header{0xfab11bafU, version};
        const auto bytes = std::as_bytes(std::span(&header, 1));
        CHECK(metadata_header(BinaryView(bytes))->version == version);
        CHECK(!metadata_header(BinaryView(bytes.first(7))));
    }
    const MetadataHeader bad{0, 39};
    CHECK(!metadata_header(BinaryView(std::as_bytes(std::span(&bad, 1)))));
    std::array<std::byte, 12> unaligned{};
    const uint32_t sentinel = 0x12345678;
    std::memcpy(unaligned.data() + 1, &sentinel, sizeof(sentinel));
    CHECK(BinaryView(unaligned).at<uint32_t>(1) == sentinel);
    CHECK(!BinaryView(unaligned).at<uint64_t>(8));
    const uintptr_t code_base = 0x100000;
    std::array<uint32_t, 4> getter{0xf0000008U, 0xf9410100U, 0xb5000040U, 0xd65f03c0U};
    auto read_code = [&](uintptr_t address, void* target, size_t size) {
        if (!range_contains(code_base, code_base + sizeof(getter), address, size))
            return false;
        std::memcpy(target, reinterpret_cast<const std::byte*>(getter.data()) + address - code_base,
                    size);
        return true;
    };
    CHECK(aarch64_lazy_global(code_base, read_code) == 0x103200);
    getter[2] = 0xb5000041U; // A branch on x1 cannot validate a load of x0.
    CHECK(!aarch64_lazy_global(code_base, read_code));
    getter[0] = 0x14000000U; // Cycle: bounded branch following must terminate.
    CHECK(!aarch64_lazy_global(code_base, read_code));
    CHECK(!aarch64_lazy_global(code_base + 1, read_code));
    getter = {0xf0000008U, 0xf9410108U, 0xf9400100U, 0xd65f03c0U};
    const auto got_getter = aarch64_pointer_getter(code_base, read_code);
    CHECK(got_getter && got_getter->address == 0x103200 && got_getter->base_offset == 0 &&
          got_getter->indirect && !got_getter->lazy);
    getter[2] = 0xf9400900U; // LDR x0, [x8, #16].
    const auto offset_getter = aarch64_pointer_getter(code_base, read_code);
    CHECK(offset_getter && offset_getter->base_offset == 16);
    getter[2] = 0xf9400108U; // Another intermediate load exceeds the supported chain.
    CHECK(!aarch64_pointer_getter(code_base, read_code));
    std::array<uint32_t, 6> predicate{0xf0000008U, 0xf9410108U, 0xf9400908U,
                                      0xeb00011fU, 0x1a9f17e0U, 0xd65f03c0U};
    const auto read_predicate = [&](uintptr_t address, void* target, size_t size) {
        if (!range_contains(code_base, code_base + sizeof(predicate), address, size))
            return false;
        std::memcpy(target,
                    reinterpret_cast<const std::byte*>(predicate.data()) + address - code_base,
                    size);
        return true;
    };
    const auto chain = aarch64_vm_thread_chain(code_base, read_predicate);
    CHECK(chain && chain->global == 0x103200 && chain->offset == 16);
    predicate[3] ^= 1;
    CHECK(!aarch64_vm_thread_chain(code_base, read_predicate));
    predicate[0] = 0x14000000U;
    CHECK(!aarch64_vm_thread_chain(code_base, read_predicate));
    auto temporary = (std::filesystem::temp_directory_path() / "il2cpp-tests-XXXXXX").string();
    auto* dir = mkdtemp(temporary.data());
    CHECK(dir);
    const std::filesystem::path root(dir);
    {
        const int directory = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        CHECK(directory >= 0);
        bool flag = true;
        CHECK(read_flag(-1, "structured", flag) == EBADF && !flag);
        CHECK(read_flag(directory, "structured", flag) == 0 && !flag);
        const auto setting = root / "structured";
        std::ofstream(setting).close();
        CHECK(read_flag(directory, "structured", flag) == 0 && flag);
        std::ofstream(setting) << "invalid";
        CHECK(read_flag(directory, "structured", flag) == EINVAL && !flag);
        CHECK(std::filesystem::remove(setting));
        std::filesystem::create_directory(setting);
        CHECK(read_flag(directory, "structured", flag) == EINVAL && !flag);
        CHECK(std::filesystem::remove(setting));
        std::filesystem::create_symlink(root / "missing", setting);
        CHECK(read_flag(directory, "structured", flag) == EINVAL && !flag);
        CHECK(std::filesystem::remove(setting));
        constexpr std::string_view fallback = "com.example.default";
        std::string selection = "com.example.stale";
        CHECK(read_targets(-1, fallback, selection) == EBADF && selection.empty());
        CHECK(read_targets(directory, fallback, selection) == 0 && selection == fallback);
        const auto config = root / "targets.txt";
        std::ofstream(config).close();
        CHECK(read_targets(directory, fallback, selection) == 0 && selection.empty());
        std::string full = "com.example.override\n#";
        full.resize(4096, 'x');
        std::ofstream(config) << full;
        CHECK(read_targets(directory, fallback, selection) == 0 && selection == full);
        std::ofstream(config, std::ios::app) << 'x';
        CHECK(read_targets(directory, fallback, selection) == EFBIG && selection.empty());
        CHECK(std::filesystem::remove(config));
        std::filesystem::create_symlink(root / "missing", config);
        CHECK(read_targets(directory, fallback, selection) != 0 && selection.empty());
        CHECK(std::filesystem::remove(config));
        CHECK(std::filesystem::create_directory(config));
        CHECK(read_targets(directory, fallback, selection) == EINVAL && selection.empty());
        CHECK(std::filesystem::remove(config));
        const int fifo = mkfifo(config.c_str(), 0600);
#if defined(__ANDROID__)
        // Some Android shell domains cannot create named pipes. The directory
        // test above still covers nonregular files. Both Linux CI jobs require FIFO coverage.
        if (fifo != 0 && (errno == EACCES || errno == EPERM)) {
            std::cout << "FIFO creation denied by Android (errno=" << errno << ")\n";
        } else
#endif
        {
            CHECK(fifo == 0);
            CHECK(read_targets(directory, fallback, selection) == EINVAL && selection.empty());
            CHECK(std::filesystem::remove(config));
        }
        CHECK(close(directory) == 0);
    }
    {
        std::ofstream old(root / "dump.cs");
        old << "previous";
    }
    {
        AtomicOutput output(dir);
        CHECK(output.good());
        CHECK(output.write("unfinished"));
    }
    CHECK(read_file(root / "dump.cs") == "previous");
    {
        AtomicOutput limited(dir, "dump.cs", 10);
        CHECK(limited.write("header"));
        CHECK(limited.write("data"));
        CHECK(limited.write({}));
        CHECK(!limited.write("!"));
        CHECK(limited.bytes() == 10);
        CHECK(!limited.commit());
    }
    CHECK(read_file(root / "dump.cs") == "previous");
    CHECK(std::distance(std::filesystem::directory_iterator(root),
                        std::filesystem::directory_iterator{}) == 1);
    {
        AtomicOutput output(dir);
        CHECK(output.write("complete"));
        CHECK(output.commit());
    }
    CHECK(read_file(root / "dump.cs") == "complete");
    {
        AtomicOutput output(dir, "../escape");
        CHECK(!output.good());
    }
    {
        AtomicOutput output(dir, std::string("dump.cs\0suffix", 14));
        CHECK(!output.good());
    }
    {
        AtomicOutput output(root.string() + '\0' + "ignored");
        CHECK(!output.good());
    }
    {
        AtomicOutput output((root / "missing").string());
        CHECK(!output.good());
    }
    {
        for (size_t size : {224U, 225U, 4096U}) {
            const auto suffix = std::string(size, 'x');
            const auto name = output_filename("sample.app:" + suffix);
            CHECK(name.size() <= 232);
            CHECK(name.starts_with("dump-~") == (size > 224));
            CHECK(name != output_filename("sample.app:" + suffix + "z"));
            CHECK(name == output_filename("sample.app:" + suffix));
            AtomicOutput output(dir, name, 10);
            CHECK(output.write("0123456789") && output.commit());
            CHECK(!output.commit() && !output.write("a"));
            CHECK(read_file(root / name) == "0123456789");
        }
        const auto name = output_filename("sample.app:" + std::string(84, '/'));
        CHECK(name.starts_with("dump-~"));
        CHECK(output_filename("sample.app:" + name.substr(5, name.size() - 8)) != name);
        AtomicOutput output(dir, name);
        CHECK(output.good() && output.write("expanded") && output.commit());
        CHECK(read_file(root / name) == "expanded");
    }
    {
        AtomicOutput older(dir), newer(dir);
        CHECK(older.write("older") && newer.write("newer"));
        CHECK(newer.commit() && read_file(root / "dump.cs") == "newer");
        CHECK(older.commit() && read_file(root / "dump.cs") == "older");
        CHECK(std::filesystem::create_directory(root / "cannot-replace"));
        AtomicOutput failed(dir, "cannot-replace");
        CHECK(failed.write("test") && !failed.commit());
        CHECK(failed.error().starts_with("publish output:"));
    }
    for (const auto& file : std::filesystem::directory_iterator(root))
        CHECK(!file.path().filename().string().ends_with(".tmp"));
    {
        // Abandon a writer without running destructors, as on abrupt process exit.
        const auto child = fork();
        CHECK(child >= 0);
        if (child == 0) {
            AtomicOutput interrupted(dir);
            _exit(interrupted.write("truncated") ? 0 : 1);
        }
        int status = 0;
        CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
        CHECK(read_file(root / "dump.cs") == "older");
        const auto leftover = root / (".dump.cs." + std::to_string(child) + ".0.tmp");
        CHECK(std::filesystem::is_regular_file(leftover));
        AtomicOutput recovery(dir);
        CHECK(recovery.write("recovered") && recovery.commit());
        CHECK(read_file(root / "dump.cs") == "recovered");
        CHECK(std::filesystem::is_regular_file(leftover));
    }
    std::filesystem::create_directory_symlink(root, root / "symlink");
    {
        AtomicOutput output((root / "symlink").string());
        CHECK(!output.good());
    }
    std::filesystem::remove_all(root);
#if defined(__linux__)
    const auto memory_fds = [] {
        size_t count = 0;
        for (const auto& item : std::filesystem::directory_iterator("/proc/self/fd")) {
            std::error_code error;
            const auto target = std::filesystem::read_symlink(item.path(), error);
            if (!error && target.filename() == "mem")
                ++count;
        }
        return count;
    };
    const auto before_fds = memory_fds();
    {
        Memory unused;
        Memory shared(Memory::Backend::ProcMem);
        CHECK(memory_fds() == before_fds);
        std::atomic<bool> valid{true};
        std::array<std::thread, 4> readers;
        for (auto& reader : readers)
            reader = std::thread([&] {
                for (unsigned i = 0; i < 1000; ++i)
                    if (shared.read<uint32_t>(reinterpret_cast<uintptr_t>(&sentinel)) != sentinel)
                        valid = false;
            });
        for (auto& reader : readers)
            reader.join();
        CHECK(valid);
        CHECK(memory_fds() == before_fds + 1);
    }
    CHECK(memory_fds() == before_fds);
    Memory memory;
    Memory proc_memory(Memory::Backend::ProcMem);
    CHECK(memory.read<uint32_t>(reinterpret_cast<uintptr_t>(&sentinel)) == sentinel);
    CHECK(proc_memory.read<uint32_t>(reinterpret_cast<uintptr_t>(&sentinel)) == sentinel);
    CHECK(!proc_memory.read<uint32_t>(1));
    CHECK(!memory.read<uint32_t>(0));
    CHECK(!memory.read<uint32_t>(1));
    CHECK(!memory.read<uint32_t>(std::numeric_limits<uintptr_t>::max()));
    const std::array<uintptr_t, 2> pointer_values{0x1234, 0x5678};
    std::array<uintptr_t, 3> addresses{reinterpret_cast<uintptr_t>(&pointer_values[0]), 0,
                                       reinterpret_cast<uintptr_t>(&pointer_values[1])};
    std::array<uintptr_t, 3> received{};
    CHECK(!memory.read_pointers(addresses, received));
    CHECK(received[0] == 0x1234 && received[1] == 0 && received[2] == 0x5678);
    addresses[1] = addresses[0];
    CHECK(memory.read_pointers(addresses, received));
    CHECK(proc_memory.read_pointers(addresses, received));
    CHECK(received[0] == 0x1234 && received[1] == 0x1234 && received[2] == 0x5678);
    CHECK(received[1] == 0x1234);
    CHECK(!memory.read_pointers(addresses, std::span<uintptr_t>(received).first(1)));
    const size_t page_size = static_cast<size_t>(sysconf(_SC_PAGESIZE));
    auto* arena = static_cast<char*>(
        mmap(nullptr, 2 * page_size, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0));
    CHECK(arena != MAP_FAILED);
    auto stale_maps = Maps::read_self();
    CHECK(mprotect(arena, page_size, PROT_READ | PROT_WRITE) == 0);
    std::memcpy(arena, "newly committed", 16);
    CHECK(memory.string(reinterpret_cast<uintptr_t>(arena), stale_maps) == "newly committed");
    arena[page_size - 1] = 0;
    CHECK(memory.string(reinterpret_cast<uintptr_t>(arena + page_size - 1), stale_maps) == "");
    std::memset(arena, 'x', 8);
    CHECK(!memory.string(reinterpret_cast<uintptr_t>(arena), stale_maps, 8));
    CHECK(munmap(arena, 2 * page_size) == 0);
    CHECK(!proc_memory.read<uint32_t>(reinterpret_cast<uintptr_t>(arena)));
#if UINTPTR_MAX == UINT32_MAX
    // A high-address hint without MAP_FIXED cannot overwrite an existing mapping.
    uint32_t* high = nullptr;
    for (uintptr_t hint : {0xa0000000U, 0x90000000U, 0xb0000000U, 0x80000000U}) {
        auto* candidate = static_cast<uint32_t*>(mmap(reinterpret_cast<void*>(hint), page_size,
                                                      PROT_READ | PROT_WRITE,
                                                      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0));
        if (candidate == MAP_FAILED)
            continue;
        if (reinterpret_cast<uintptr_t>(candidate) > INT32_MAX) {
            high = candidate;
            break;
        }
        CHECK(munmap(candidate, page_size) == 0);
    }
    if (high) {
        *high = sentinel;
        CHECK(proc_memory.read<uint32_t>(reinterpret_cast<uintptr_t>(high)) == sentinel);
        CHECK(munmap(high, page_size) == 0);
        std::cout << "32-bit memory read above 2 GiB passed\n";
    } else {
        // Some ARM kernels expose at most 2 GiB of user address space. Keep
        // the regression mandatory on CI's 32-bit x86 runner, where it is available.
        std::cout << "High-address mapping unavailable on this kernel\n";
        CHECK(!require_high_address);
    }
#endif
#endif
    std::cout << checks << " checks passed\n";
}
