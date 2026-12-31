#include "report/bundle.h"
#include "report/model.h"
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <unistd.h>
using namespace dumper::report;
#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            std::cerr << "report test line " << __LINE__ << ": " #x "\n";                          \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)
int main(int argc, char** argv) {
    CHECK(Sha256::sum("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    CHECK(Sha256::sum("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    CHECK(Sha256::sum(std::string(1000000, 'a')) ==
          "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
    Sha256 incremental;
    for (char c : std::string("abc"))
        incremental.update(std::string_view(&c, 1));
    CHECK(incremental.hex() == Sha256::sum("abc"));
    CHECK(incremental.hex() == incremental.hex());
    incremental.update("def");
    CHECK(incremental.hex() == Sha256::sum("abcdef"));
    for (size_t size : {55, 56, 63, 64, 65, 119, 120, 127, 128, 129, 8193}) {
        std::string bytes(size, 'x');
        for (size_t i = 0; i < size; i++)
            bytes[i] = char(i % 256);
        Sha256 sliced;
        for (size_t i = 0; i < size; i += 13)
            sliced.update(std::string_view(bytes).substr(i, 13));
        CHECK(sliced.hex() == Sha256::sum(bytes));
    }
    Identity a("ab", "c", ""), b("a", "bc", "");
    CHECK(a.key() != b.key());
    CHECK(a.key() == Identity("ab", "c", "").key());
    Json j;
    j.string(std::string_view("a\0b\n\"\\", 7));
    CHECK(j.view() == "\"a\\u0000b\\u000a\\\"\\\\\\u0000\"");
    CHECK(j.good());
    Json utf;
    utf.string("名字😀");
    CHECK(utf.view() == "\"名字😀\"" && utf.good());
    Json broken;
    broken.string("\xff");
    CHECK(!broken.good());
    Json bound(4);
    bound.string("ab");
    CHECK(bound.good());
    bound.raw("!");
    CHECK(!bound.good());
    bound.clear();
    bound.string("");
    CHECK(bound.good() && bound.view() == "\"\"");
    broken.clear();
    broken.string("reset");
    CHECK(broken.good() && broken.view() == "\"reset\"");
    Json large;
    large.string(std::string(256 * 1024, 'x'));
    CHECK(large.good() && large.retained_capacity() >= 256 * 1024);
    large.clear();
    CHECK(large.retained_capacity() <= kRetainedRecordBytes);
    large.string("small after large");
    CHECK(large.good() && large.view() == "\"small after large\"");
    Declaration record;
    record.kind = "field";
    record.id = "a0.t0.f0";
    record.owner = "a0.t0";
    record.name = "Count";
    record.type = "System.UInt64";
    record.type_state = "available";
    record.has_flags = true;
    record.flags = 86;
    record.value.state = "available";
    record.value.type = record.type;
    record.value.literal = "18446744073709551615";
    record.value.data = "ffffffffffffffff";
    record.value.encoding = "little-endian";
    record.offset = 0;
    record.key = Identity("Fixture.Example", "field", record.name).key();
    Json output;
    CHECK(serialize(output, record));
    CHECK(output.view().ends_with("}}\n"));
    CHECK(output.view().find("\"literal\":\"18446744073709551615\"") != std::string_view::npos);
    CHECK(output.view().find("\"data\":\"ffffffffffffffff\"") != std::string_view::npos);
    CHECK(output.view().find("\"va\":null") != std::string_view::npos);
    CHECK(output.view().find("\"offset\":\"0x0\"") != std::string_view::npos);
    CHECK(output.view().find("\"flags\":86") != std::string_view::npos);
    CHECK(output.view().find("\"token\":null") != std::string_view::npos);
    Declaration unavailable_property;
    unavailable_property.kind = "property";
    unavailable_property.reason = "missing-accessor-information";
    Json property_json;
    CHECK(serialize(property_json, unavailable_property));
    CHECK(property_json.view().find("\"declaration_flags\":null") != std::string_view::npos);
    std::cout << output.view();
    std::string temporary =
        (std::filesystem::temp_directory_path() / "report-tests-XXXXXX").string();
    CHECK(argc <= 2);
    const char* selected = argc == 2 ? argv[1] : mkdtemp(temporary.data());
    CHECK(selected != nullptr);
    const std::string directory(selected);
    CHECK(argc <= 2 && std::filesystem::is_directory(directory));
    const auto root = std::filesystem::path(directory);
    std::ofstream(root / "previous.cs") << "previous";
    auto fill = [&](Bundle& bundle) {
        Declaration assembly;
        assembly.kind = "assembly";
        assembly.id = "a0";
        assembly.name = "Fixture.dll";
        assembly.key = Identity("", "assembly", assembly.name).key();
        CHECK(bundle.declaration(assembly));
        Declaration type;
        type.kind = "type";
        type.id = "t0";
        type.owner = assembly.id;
        type.owner_key = assembly.key;
        type.name = type.raw_name = "Example";
        type.space = "Fixture";
        type.category = "class";
        Identity type_identity(assembly.key, "type", type.raw_name);
        type_identity.add(type.space);
        type_identity.add("");
        type.key = type_identity.key();
        CHECK(bundle.declaration(type));
        Declaration field = record;
        field.id = "t0.field.0";
        field.owner = type.id;
        field.owner_key = type.key;
        field.key = Identity(type.key, "field", field.name).key();
        field.value.encoding = "little-endian";
        field.value.data = "ffffffffffffffff";
        CHECK(bundle.declaration(field));
        CHECK(bundle.csharp("public class Example {}\n"));
    };
    dumper::format::Totals counts;
    counts.classes = 1;
    counts.fields = 1;
    std::string published;
    {
        Bundle bundle(directory, "fixture.app");
        CHECK(bundle.good());
        fill(bundle);
        CHECK(bundle.publish(counts));
        published = bundle.path();
        CHECK(!bundle.csharp("late"));
        CHECK(bundle.error() == "report file closed");
    }
    CHECK(std::filesystem::is_regular_file(published + "/manifest.json"));
    size_t total = 0;
    for (auto name : {"manifest.json", "diagnostics.json", "declarations.jsonl", "dump.cs"})
        total += std::filesystem::file_size(published + "/" + name);
    {
        Bundle exact(directory, "fixture.app", total);
        fill(exact);
        CHECK(exact.publish(counts));
    }
    {
        Bundle limited(directory, "fixture.app", total - 1);
        fill(limited);
        CHECK(!limited.publish(counts));
        CHECK(limited.error() == "report byte budget exceeded");
    }
    {
        Bundle unfinished(directory, "fixture.app");
        CHECK(unfinished.csharp("partial"));
    }
    {
        Bundle invalid(directory, "fixture.app");
        Declaration bad;
        bad.name = "\xff";
        CHECK(!invalid.declaration(bad));
        CHECK(invalid.error() == "invalid declaration serialization");
        bad.name = "valid after failure";
        CHECK(!invalid.declaration(bad));
        CHECK(!invalid.publish(counts));
    }
    size_t generations = 0;
    for (const auto& item : std::filesystem::directory_iterator(root / "reports")) {
        CHECK(item.path().filename().string().starts_with("run-"));
        CHECK(std::filesystem::is_regular_file(item.path() / "manifest.json"));
        ++generations;
    }
    CHECK(generations == 2);
    std::filesystem::create_directory(root / "invalid");
    std::filesystem::create_directory_symlink(root / "reports", root / "invalid/reports");
    {
        Bundle linked((root / "invalid").string(), "fixture.app");
        CHECK(!linked.good() && linked.error() == "invalid reports directory");
    }
    CHECK(std::filesystem::is_regular_file(published + "/manifest.json"));
    if (argc == 1)
        std::filesystem::remove_all(root);
    else
        std::cout << "FIXTURE=" << published << '\n';
    std::cout << "report checks passed\n";
}
