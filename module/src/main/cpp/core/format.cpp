#include "format.h"
#include "../il2cpp-tabledefs.h"
#include <cmath>
#include <cstring>
#include <limits>
#include <sstream>
#include <type_traits>

namespace dumper::format {
namespace {
constexpr char digits[] = "0123456789ABCDEF";
// RFC 3629. Reject overlong sequences, UTF-16 surrogate code points and
// values above U+10FFFF. On an error consume just the offending byte.
size_t sequence(std::string_view s) {
    const auto first = static_cast<unsigned char>(s.front());
    if (first < 128)
        return 1;
    if (first < 0xc2 || first > 0xf4)
        return 0;
    const size_t length = first < 0xe0 ? 2 : first < 0xf0 ? 3 : 4;
    if (s.size() < length)
        return 0;
    for (size_t i = 1; i < length; ++i)
        if ((s[i] & 0xc0) != 0x80)
            return 0;
    const auto second = static_cast<unsigned char>(s[1]);
    if ((first == 0xe0 && second < 0xa0) || (first == 0xed && second >= 0xa0) ||
        (first == 0xf0 && second < 0x90) || (first == 0xf4 && second >= 0x90))
        return 0;
    return length;
}

template <typename T> std::string scalar(const std::array<std::byte, 8>& bytes) {
    T value{};
    std::memcpy(&value, bytes.data(), sizeof(value));
    if constexpr (std::is_floating_point_v<T>) {
        std::string prefix = sizeof(T) == 4 ? "float." : "double.";
        if (std::isnan(value))
            return prefix + "NaN";
        if (std::isinf(value))
            return prefix + (value < 0 ? "NegativeInfinity" : "PositiveInfinity");
        std::ostringstream text;
        text.imbue(std::locale::classic());
        text.precision(std::numeric_limits<T>::max_digits10);
        text << value << (sizeof(T) == 4 ? 'F' : 'D');
        return text ? text.str() : std::string{};
    } else
        return std::to_string(value);
}
} // namespace

void Text::hex(uint64_t value) {
    char buffer[16];
    const auto result = std::to_chars(buffer, buffer + sizeof(buffer), value, 16);
    if (result.ec != std::errc{})
        good_ = false;
    else
        *this << std::string_view(buffer, static_cast<size_t>(result.ptr - buffer));
}

bool valid_utf8(std::string_view text) {
    while (!text.empty()) {
        const auto length = sequence(text);
        if (!length)
            return false;
        text.remove_prefix(length);
    }
    return true;
}

bool escape_name(std::string& text) {
    std::string escaped;
    const bool reserved = text == "<unknown>" || text == "<invalid-name>" || text == "<type-limit>";
    size_t start = 0;
    for (size_t i = 0; i < text.size();) {
        const auto c = static_cast<unsigned char>(text[i]);
        const auto rest = std::string_view(text).substr(i);
        size_t length = sequence(rest);
        const bool separator = rest.starts_with("\xC2\x85") || rest.starts_with("\xE2\x80\xA8") ||
                               rest.starts_with("\xE2\x80\xA9");
        if (length && !separator && c >= 32 && c != 127 && c != '\\' && !(reserved && i == 0)) {
            i += length;
            continue;
        }
        escaped.append(text, start, i - start);
        if (c == '\\')
            escaped += "\\\\";
        else {
            escaped += "\\x";
            escaped += digits[c >> 4];
            escaped += digits[c & 15];
        }
        start = ++i;
    }
    if (!start)
        return false;
    escaped.append(text, start);
    text.swap(escaped);
    return true;
}

std::string quoted(std::u16string_view value, char delimiter) {
    std::string result(1, delimiter);
    for (char16_t unit : value) {
        if (unit == '\\' || unit == static_cast<char16_t>(delimiter)) {
            result += '\\';
            result += static_cast<char>(unit);
        } else if (unit == 0)
            result += "\\0";
        else if (unit == '\n')
            result += "\\n";
        else if (unit == '\r')
            result += "\\r";
        else if (unit == '\t')
            result += "\\t";
        else if (unit >= 32 && unit <= 126)
            result += static_cast<char>(unit);
        else {
            result += "\\u";
            for (int shift : {12, 8, 4, 0})
                result += digits[(unit >> shift) & 15];
        }
    }
    result += delimiter;
    return result;
}

std::string number(std::string_view type, const std::array<std::byte, 8>& bytes) {
    if (type == "System.SByte")
        return scalar<int8_t>(bytes);
    if (type == "System.Byte")
        return scalar<uint8_t>(bytes);
    if (type == "System.Int16")
        return scalar<int16_t>(bytes);
    if (type == "System.UInt16")
        return scalar<uint16_t>(bytes);
    if (type == "System.Int32")
        return scalar<int32_t>(bytes);
    if (type == "System.UInt32")
        return scalar<uint32_t>(bytes);
    if (type == "System.Int64")
        return scalar<int64_t>(bytes);
    if (type == "System.UInt64")
        return scalar<uint64_t>(bytes);
    if (type == "System.Boolean")
        return bytes[0] == std::byte{0} ? "false" : bytes[0] == std::byte{1} ? "true" : "";
    if (type == "System.Char") {
        char16_t c{};
        std::memcpy(&c, bytes.data(), sizeof(c));
        return quoted(std::u16string_view(&c, 1), '\'');
    }
    if (type == "System.Single")
        return scalar<float>(bytes);
    if (type == "System.Double")
        return scalar<double>(bytes);
    return {};
}

std::string_view access(uint32_t flags, bool method) {
    constexpr std::array<std::string_view, 8> names{"",
                                                    "private ",
                                                    "private protected ",
                                                    "internal ",
                                                    "protected ",
                                                    "protected internal ",
                                                    "public ",
                                                    ""};
    auto value = names[flags & 7];
    return value.empty() && method ? "private " : value;
}
void modifiers(Text& out, uint32_t flags) {
    out << access(flags, true);
    if (flags & METHOD_ATTRIBUTE_STATIC)
        out << "static ";
    if (flags & METHOD_ATTRIBUTE_ABSTRACT) {
        out << "abstract ";
        if (!(flags & METHOD_ATTRIBUTE_NEW_SLOT))
            out << "override ";
    } else if (flags & METHOD_ATTRIBUTE_FINAL) {
        if ((flags & METHOD_ATTRIBUTE_VIRTUAL) && !(flags & METHOD_ATTRIBUTE_NEW_SLOT))
            out << "sealed override ";
    } else if (flags & METHOD_ATTRIBUTE_VIRTUAL)
        out << ((flags & METHOD_ATTRIBUTE_NEW_SLOT) ? "virtual " : "override ");
    if (flags & METHOD_ATTRIBUTE_PINVOKE_IMPL)
        out << "extern ";
}

Accessors property_access(bool get, uint32_t getter, bool set, uint32_t setter) {
    Accessors result{get ? getter : setter, {}, {}, get || set};
    if (!get || !set)
        return result;
    const auto g = getter & 7U, s = setter & 7U;
    // Protected and internal are incomparable. Do not invent a wider
    // declaration for malformed metadata.
    if (((getter ^ setter) & METHOD_ATTRIBUTE_STATIC) || (g == 3 && s == 4) || (s == 3 && g == 4) ||
        g == 7 || s == 7)
        result.consistent = false;
    else if (g < s) {
        result.flags = setter;
        result.getter = access(getter, true);
    } else if (s < g)
        result.setter = access(setter, true);
    return result;
}
void Totals::address(bool va, bool rva) {
    missing_va += !va;
    missing_rva += !rva;
    partial_addresses += va && !rva;
}
bool Totals::warnings() const {
    return missing_names || unreadable_names || repaired_names || missing_types ||
           unavailable_values || incomplete_properties || incomplete_generics ||
           incomplete_owners || missing_rva || missing_va || missing_parameters;
}
std::string Totals::summary() const {
    std::ostringstream out;
    out.imbue(std::locale::classic());
    out << "status=" << (warnings() ? "complete-with-warnings" : "complete")
        << " classes=" << classes << " fields=" << fields << " properties=" << properties
        << " methods=" << methods << " missing_names=" << missing_names
        << " unreadable_names=" << unreadable_names << " repaired_names=" << repaired_names
        << " missing_types=" << missing_types << " unavailable_values=" << unavailable_values
        << " incomplete_properties=" << incomplete_properties
        << " incomplete_generics=" << incomplete_generics
        << " incomplete_owners=" << incomplete_owners
        << " missing_parameters=" << missing_parameters << " missing_va=" << missing_va
        << " missing_rva=" << missing_rva << " partial_addresses=" << partial_addresses
        << " empty_images=" << empty_images;
    return out ? out.str() : std::string{};
}
} // namespace dumper::format
