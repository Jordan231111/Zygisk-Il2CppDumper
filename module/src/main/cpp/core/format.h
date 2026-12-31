#pragma once
#include <array>
#include <charconv>
#include <cstdint>
#include <limits>
#include <span>
#include <string>
#include <string_view>

namespace dumper::format {
// Check capacity before each append. Reuse storage between classes, but never
// retain a second copy to hand to the synchronous file writer.
class Text {
  public:
    explicit Text(size_t limit) : limit_(limit) {}
    Text& operator<<(std::string_view value) {
        if (good_ && value.size() <= limit_ - text_.size())
            text_.append(value);
        else
            good_ = false;
        return *this;
    }
    Text& operator<<(char value) { return *this << std::string_view(&value, 1); }
    void hex(uint64_t value);
    std::string_view view() const { return text_; }
    size_t capacity() const { return text_.capacity(); }
    explicit operator bool() const { return good_; }
    void clear(size_t retained_limit = std::numeric_limits<size_t>::max()) {
        if (text_.capacity() > retained_limit)
            std::string{}.swap(text_);
        else
            text_.clear();
        good_ = true;
    }

  private:
    const size_t limit_;
    std::string text_;
    bool good_{true};
};

bool escape_name(std::string& text);
bool valid_utf8(std::string_view text);
std::string quoted(std::u16string_view value, char delimiter);
std::string number(std::string_view type, const std::array<std::byte, 8>& bytes);
std::string_view access(uint32_t flags, bool method);
void modifiers(Text& out, uint32_t flags);
struct Accessors {
    uint32_t flags;
    std::string_view getter, setter;
    bool consistent;
};
Accessors property_access(bool get, uint32_t getter, bool set, uint32_t setter);

struct Totals {
    size_t classes{}, fields{}, properties{}, methods{};
    size_t missing_names{}, unreadable_names{}, repaired_names{}, missing_types{};
    size_t unavailable_values{}, incomplete_properties{}, incomplete_generics{},
        incomplete_owners{};
    size_t missing_va{}, missing_rva{}, partial_addresses{}, missing_parameters{};
    size_t empty_images{}, name_hits{}, type_hits{};
    void address(bool va, bool rva);
    bool warnings() const;
    std::string summary() const;
};
} // namespace dumper::format
