#include "core/output.h"
#include "discovery.h"
#include "il2cpp_dump.h"
#include "xdl.h"
#include <dlfcn.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <unistd.h>
int exercise_runtime(int argc, char** argv, bool translated) {
    if (argc < 3)
        return 2;
    bool structured = false, use_loader = true, keep = false;
    for (int i = 3; i < argc; ++i) {
        const std::string flag = argv[i];
        if (flag == "--structured")
            structured = true;
        else if (flag == "--maps")
            use_loader = false;
        else if (flag == "--keep")
            keep = true;
        else
            return 2;
    }
    void* library = dlopen(argv[1], RTLD_NOW);
    if (!library) {
        std::cerr << dlerror() << '\n';
        return 2;
    }
    auto configure = reinterpret_cast<void (*)(int)>(dlsym(library, "fixture_configure"));
    auto attached = reinterpret_cast<int (*)()>(dlsym(library, "fixture_attached"));
    auto method_address =
        reinterpret_cast<uintptr_t (*)()>(dlsym(library, "fixture_method_address"));
    if (!configure || !attached || !method_address)
        return 2;
    const int mode = std::stoi(argv[2]);
    if (mode < 0 || mode > 35 || mode == 1 || (mode == 35 && !structured))
        return 2;
    configure(mode);
    void* handle = dumper::discover_il2cpp(true, use_loader, translated);
    if (!handle) {
        std::cerr << "discovery failed\n";
        return 1;
    }
    auto root =
        std::filesystem::temp_directory_path() / ("il2cpp-runtime-" + std::to_string(getpid()));
    std::filesystem::create_directories(root / "files");
    std::string process = "test.il2cpp.fixture";
    if (mode == 23)
        process += ":" + std::string(84, '/');
    auto destination = root / "files" / dumper::output_filename(process);
    const auto previous_path = mode == 35 ? destination / "previous.cs" : destination;
    if (mode == 35)
        std::filesystem::create_directory(destination);
    {
        std::ofstream previous(previous_path);
        previous << "previous";
    }
    dumper::Outcome outcome;
    const bool result = dumper::dump_runtime(
        handle, root.string(),
        dumper::DumpOptions{1, false, process, translated, mode == 20 ? 0U : 300U, structured},
        &outcome);
    std::ifstream input(previous_path);
    const std::string text(std::istreambuf_iterator<char>(input), {});
    using dumper::State;
    const auto& t = outcome.totals;
    const bool has_reports = std::filesystem::is_directory(root / "files/reports");
    bool valid = attached() == 0 &&
                 std::distance(std::filesystem::directory_iterator(root / "files"),
                               std::filesystem::directory_iterator{}) == (has_reports ? 2 : 1);
    valid &= !has_reports || structured;
    valid &= outcome.legacy_published == result;
    if (has_reports) {
        size_t generations = 0;
        for (const auto& entry : std::filesystem::directory_iterator(root / "files/reports")) {
            valid &= entry.path().filename().string().starts_with("run-") &&
                     std::filesystem::is_regular_file(entry.path() / "manifest.json");
            ++generations;
        }
        valid &= generations == size_t(result || mode == 35);
    }
    if (result)
        valid &= outcome.stage == "complete" && t.classes == 2 && t.methods == 3 &&
                 text.ends_with("// Report: " + t.summary() + "\n");
    if (result)
        valid &= text.find(mode == 14 ? "// Type ID: 1.0" : "// Type ID: 0.0") != std::string::npos;
    if (mode == 35) {
        valid &= !result && text == "previous" && outcome.state == State::Failed &&
                 outcome.stage == "output" && outcome.reason.starts_with("publish output:") &&
                 !outcome.report_directory.empty() &&
                 std::filesystem::is_regular_file(outcome.report_directory + "/manifest.json");
    } else if (mode == 17 || mode == 18) {
        valid &= result && outcome.state == State::Warnings && t.incomplete_owners > 0 &&
                 text.find("class <unknown>.Player") != std::string::npos;
    } else if (mode == 19) {
        valid &= result && outcome.state == State::Warnings && t.unavailable_values == 1 &&
                 text.find("Negative /* value unavailable */;") != std::string::npos &&
                 text.find("enum State /* underlying type unavailable */") != std::string::npos &&
                 t.missing_types > 0;
    } else if (mode == 10) {
        constexpr std::string_view golden = R"CS(public class Container`1.Player
{
	// Fields
	public const System.Int32 Answer = 42; // 0x0
	public const System.Int32 Zero = 0; // 0x0
	public const System.UInt64 Biggest = 18446744073709551615; // 0x0
	public const System.String Nothing = null; // 0x0
	public const System.String Empty = ""; // 0x0
	public const System.String Text = "x\n\"\0"; // 0x0
	public const Fixture.Container`1.Player Unknown /* value unsupported */; // 0x0
	public System.Int32 a\x0Ab; // 0x0
	public System.Int32 a?b; // 0x0
	public System.Int32 a\\x0Ab; // 0x0
	public System.Int32 名字😀; // 0x0
	public System.Int32 broken\xFF; // 0x0
	public System.Int32 <unknown>; // 0x0
	public System.Int32 <invalid-name>; // 0x0

	// Properties
	public System.String Name { get; private set; }
	public System.String Item[System.Int32 value] { private protected get; set; }
	public System.String Item[System.String value] { get; }
	public System.String Write[System.Int32 value] { set; }
	public System.String Read { get; }
	public System.String IPlayer.Name { get; private set; }
	// Unknown property: Broken
	// Inconsistent property: Mismatch

	// Methods
)CS";
        valid &= result && text.find(golden) != std::string::npos &&
                 outcome.state == State::Warnings && t.fields == 15 && t.properties == 8 &&
                 t.incomplete_properties == 2 && t.unavailable_values == 1 &&
                 t.missing_names == 1 && t.repaired_names == 3 && t.unreadable_names == 1 &&
                 t.incomplete_generics > 0;
        if (!valid)
            std::cerr << text.substr(0, 4096);
    } else if (mode == 0 || mode == 6 || mode == 8 || mode == 14 || (mode >= 22 && mode <= 25)) {
        valid &= result && text.find("out System.Int32 result") != std::string::npos &&
                 text.find(mode == 24 ? "Negative = 18446744073709551615;" : "Negative = -1;") !=
                     std::string::npos &&
                 text.find("System.String Name { get; set; }") != std::string::npos &&
                 text.find("<invalid-name>") == std::string::npos;
        valid &= t.fields == 2 && t.properties == 1 && t.empty_images == size_t(mode == 14) &&
                 t.missing_va == size_t(mode == 6 ? 3 : 0) && t.missing_rva == t.missing_va &&
                 !t.partial_addresses &&
                 outcome.state == (mode == 6 ? State::Warnings : State::Complete);
        valid &= text.find(mode == 24 ? "enum State : System.UInt64"
                                      : "enum State : System.Int32") != std::string::npos;
        if (mode == 6)
            valid &= outcome.reason == "static-filter-field-absent";
        if (mode == 23)
            valid &= destination.filename().string().starts_with("dump-~") &&
                     text.find("// Process: " + process + "\n") != std::string::npos;
        if (mode == 25)
            valid &= text.find("/* impl=0x1000 */ System.Boolean TryParse(System.String value, out "
                               "System.Int32 result);") != std::string::npos;
        xdl_info_t info{};
        valid &= xdl_info(handle, XDL_DI_DLINFO, &info) == 0;
        std::ostringstream expected;
        if (mode == 6)
            expected << "// RVA: unavailable VA: 0x0";
        else
            expected << "// RVA: 0x" << std::hex
                     << (method_address() - reinterpret_cast<uintptr_t>(info.dli_fbase))
                     << " VA: 0x" << method_address();
        size_t count = 0, offset = 0;
        while ((offset = text.find(expected.str(), offset)) != std::string::npos) {
            ++count;
            ++offset;
        }
        valid &= count == 3;
    } else {
        std::string stage, reason;
        switch (mode) {
        case 2:
            stage = "enumerate";
            reason = "invalid-class-count";
            break;
        case 3:
            stage = "reflection";
            reason = "managed exception in Assembly.GetTypes";
            break;
        case 4:
            stage = "initialize";
#if defined(__aarch64__)
            reason = "runtime-getters-unready-or-unsupported";
#else
            reason = "corlib-timeout";
#endif
            break;
        case 5:
            stage = "resolve";
            reason = "il2cpp_class_get_name";
            break;
        case 7:
            stage = "enumerate";
            reason = "assembly-array-unreadable-or-changing";
            break;
        case 9:
            stage = "output";
            reason = "no-classes";
            break;
        case 11:
            stage = "dump";
            reason = "invalid setter parameter count";
            break;
        case 12:
            stage = "dump";
            reason = "invalid parameter count";
            break;
        case 13:
            stage = "dump";
            reason = "null class returned by image enumeration";
            break;
        case 15:
            stage = "initialize";
            reason = "thread-attach-failed";
            break;
        case 16:
            stage = "dump";
            reason = "field iterator limit exceeded";
            break;
        case 20:
            stage = "dump";
            reason = "dump deadline exceeded";
            break;
        case 21:
            stage = "dump";
            reason = "class output size limit exceeded";
            break;
        case 26:
        case 27:
        case 28:
        case 29:
        case 30:
        case 31:
        case 32:
        case 33:
        case 34:
            stage = "dump";
            reason = "unreadable runtime handle";
            break;
        default:
            valid = false;
        }
        valid &= !result && text == "previous" && outcome.stage == stage &&
                 outcome.reason == reason &&
                 outcome.state == ((mode == 4 || mode == 20) ? State::TimedOut : State::Failed);
    }
    if (!valid)
        std::cerr << "mode=" << mode << " stage=" << outcome.stage << " reason=" << outcome.reason
                  << " " << t.summary() << '\n';
    if (structured && result) {
        valid &= !outcome.report_directory.empty() &&
                 std::filesystem::is_regular_file(outcome.report_directory + "/manifest.json");
    }
    if (keep)
        std::cout << "OUTPUT_ROOT=" << root.string() << '\n';
    else
        std::filesystem::remove_all(root);
    xdl_close(handle);
    dlclose(library);
    std::cout << (valid ? "runtime test passed" : "runtime test FAILED") << '\n';
    return valid ? 0 : 1;
}

#ifndef DUMPER_APP_FIXTURE
int main(int argc, char** argv) { return exercise_runtime(argc, argv, false); }
#endif
