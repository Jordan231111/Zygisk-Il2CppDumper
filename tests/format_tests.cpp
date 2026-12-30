#include "core/format.h"
#include "il2cpp-tabledefs.h"
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <limits>
#include <set>
using namespace dumper::format;
namespace {
size_t checks{};
#define CHECK(x)                                                                                   \
    do {                                                                                           \
        ++checks;                                                                                  \
        if (!(x)) {                                                                                \
            std::cerr << "line " << __LINE__ << " failed: " << #x << '\n';                         \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)
template <class T> std::string literal(const char* type, T value) {
    std::array<std::byte, 8> storage{};
    std::memcpy(storage.data(), &value, sizeof(value));
    return number(type, storage);
}
std::string escaped(std::string s) {
    escape_name(s);
    return s;
}
std::string decode(std::string_view s) {
    std::string bytes;
    while (!s.empty()) {
        if (s.front() != '\\') {
            bytes += s.front();
            s.remove_prefix(1);
            continue;
        }
        if (s.starts_with("\\\\")) {
            bytes += '\\';
            s.remove_prefix(2);
            continue;
        }
        CHECK(s.size() >= 4 && s[1] == 'x');
        unsigned n{};
        auto end = std::from_chars(s.data() + 2, s.data() + 4, n, 16);
        CHECK(end.ec == std::errc{} && end.ptr == s.data() + 4);
        bytes += static_cast<char>(n);
        s.remove_prefix(4);
    }
    return bytes;
}
} // namespace
int main() {
    std::set<std::string> unique;
    for (unsigned n = 0; n < 256; ++n) {
        const std::string input = "a" + std::string(1, static_cast<char>(n)) + "b";
        const auto output = escaped(input);
        CHECK(decode(output) == input);
        CHECK(unique.insert(output).second);
        CHECK(std::all_of(output.begin(), output.end(),
                          [](unsigned char c) { return c >= 32 && c <= 126; }));
    }
    CHECK(escaped("a\nb") == "a\\x0Ab");
    CHECK(escaped("a\\x0Ab") == "a\\\\x0Ab");
    CHECK(escaped("<unknown>") != "<unknown>");
    CHECK(escaped("名字😀 café") == "名字😀 café");
    CHECK(escaped("\xC2\x80\xE0\xA0\x80\xF4\x8F\xBF\xBF") ==
          "\xC2\x80\xE0\xA0\x80\xF4\x8F\xBF\xBF");
    for (auto input :
         {"\xC0\x80", "\xED\xA0\x80", "\xF4\x90\x80\x80", "\xF5\x80\x80\x80", "\xE0\x80\x80",
          "\xF0\x80\x80\x80", "\xF0\x9F", "\x80", "\xE2\x80\xA8", "\xC2\x85"}) {
        auto output = escaped(input);
        CHECK(decode(output) == input);
        CHECK(output.size() == std::strlen(input) * 4);
    }
    CHECK(escaped(std::string(65535, '\xff')).size() == 65535 * 4);
    CHECK(quoted(u"\"", '"') == "\"\\\"\"");
    CHECK(quoted(u"😀\n", '"') == "\"\\uD83D\\uDE00\\n\"");
    CHECK(quoted(u"", '"') == "\"\"");
    CHECK(literal("System.Char", u'\'') == "'\\''");
    CHECK(literal("System.SByte", int8_t{-128}) == "-128");
    CHECK(literal("System.Byte", uint8_t{255}) == "255");
    CHECK(literal("System.Int16", INT16_MIN) == "-32768");
    CHECK(literal("System.UInt16", UINT16_MAX) == "65535");
    CHECK(literal("System.Int32", INT32_MIN) == "-2147483648");
    CHECK(literal("System.UInt32", UINT32_MAX) == "4294967295");
    CHECK(literal("System.Int64", INT64_MIN) == "-9223372036854775808");
    CHECK(literal("System.UInt64", UINT64_MAX) == "18446744073709551615");
    CHECK(literal("System.Boolean", uint8_t{0}) == "false");
    CHECK(literal("System.Boolean", uint8_t{1}) == "true");
    CHECK(literal("System.Boolean", uint8_t{2}).empty());
    CHECK(literal("System.Single", 1.25f) == "1.25F");
    CHECK(literal("System.Double", -0.0) == "-0D");
    CHECK(literal("System.Double", std::numeric_limits<double>::infinity()) ==
          "double.PositiveInfinity");
    CHECK(literal("System.Object", 0).empty());
    auto p = property_access(true, 1, true, 6);
    CHECK(p.getter == "private " && p.setter.empty() && p.flags == 6 && p.consistent);
    p = property_access(true, 22, true, 17);
    Text buffer(20);
    modifiers(buffer, p.flags);
    CHECK(buffer.view() == "public static " && p.setter == "private ");
    CHECK(!property_access(true, 22, true, 1).consistent);
    CHECK(!property_access(true, 3, true, 4).consistent);
    CHECK(!property_access(false, 0, false, 0).consistent);
    CHECK(property_access(false, 0, true, 3).flags == 3);
    CHECK(property_access(true, 6, false, 0).flags == 6);
    buffer.clear();
    buffer.hex(UINT64_MAX);
    buffer << "1234";
    CHECK(buffer && buffer.view() == "ffffffffffffffff1234");
    buffer << '!';
    CHECK(!buffer && buffer.view().size() == 20);
    buffer.clear();
    buffer << std::string(21, 'a');
    CHECK(!buffer && buffer.view().empty());
    constexpr size_t limit = 16 * 1024 * 1024;
    Text large(limit);
    const std::string chunk(256, 'a');
    for (size_t i = 0; i < 65536; i++)
        large << chunk;
    CHECK(large && large.view().size() == limit);
    large << 'x';
    CHECK(!large && large.view().size() == limit);
    Totals totals;
    CHECK(!totals.warnings());
    totals.address(true, true);
    totals.address(true, false);
    totals.address(false, false);
    CHECK(totals.warnings() && totals.missing_va == 1 && totals.missing_rva == 2 &&
          totals.partial_addresses == 1);
    CHECK(totals.summary().find("missing_va=1 missing_rva=2 partial_addresses=1") !=
          std::string::npos);
    std::cout << checks << " declaration checks passed\n";
}
