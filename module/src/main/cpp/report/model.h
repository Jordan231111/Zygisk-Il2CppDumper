#pragma once
#include "../core/format.h"
#include "checksum.h"
#include <optional>
#include <string>
#include <string_view>
#include <vector>
namespace dumper::report {
constexpr unsigned kSchemaVersion = 1;
constexpr size_t kMaxRecordBytes = 32 * 1024 * 1024;
constexpr size_t kRetainedRecordBytes = 64 * 1024;
struct Segment {
    uint32_t kind{}, flags{};
    uint64_t offset{}, vaddr{}, file_size{}, memory_size{};
};
struct Value {
    std::string_view state{"not-applicable"}, type;
    std::string literal, data, encoding;
};
struct Parameter {
    std::string name;
    std::string_view type;
    std::string_view name_state{"available"}, type_state{"unavailable"};
    uint32_t flags{};
    bool has_flags{};
    std::optional<bool> byref;
};
struct Declaration {
    std::string_view kind, id, owner, owner_key, name, type, csharp;
    std::string_view name_state{"available"}, type_state{"not-applicable"};
    std::string key, reason;
    uint32_t flags{}, implementation{};
    bool has_flags{};
    std::optional<uint64_t> token, offset, va, rva, file_offset, load_bias;
    std::optional<uint32_t> machine;
    std::string_view module, module_path, isa;
    std::vector<Segment> segments;
    std::optional<uint32_t> count, index, getter, setter, raw_flags, declaration_flags;
    std::optional<bool> is_generic, is_inflated;
    std::string_view category, space, source{"runtime-api"};
    std::optional<bool> byref;
    std::vector<Parameter> parameters;
    std::vector<std::string_view> interfaces;
    std::string_view parent, underlying, declaring, raw_name;
    std::vector<std::string> declaring_names;
    Value value;
};
class Identity {
  public:
    explicit Identity(std::string_view owner, std::string_view kind, std::string_view name);
    void add(std::string_view part);
    std::string key() const { return digest_.hex(); }

  private:
    Sha256 digest_;
};
class Json {
  public:
    explicit Json(size_t limit = kMaxRecordBytes) : text_(limit) {}
    void string(std::string_view value);
    void key(std::string_view key);
    void raw(std::string_view text) { text_ << text; }
    void number(uint64_t value) { text_ << std::to_string(value); }
    void optional(std::optional<uint64_t> value, bool hexadecimal = false);
    bool good() const { return valid_ && bool(text_); }
    std::string_view view() const { return text_.view(); }
    size_t retained_capacity() const { return text_.capacity(); }
    void clear() {
        text_.clear(kRetainedRecordBytes);
        valid_ = true;
    }

  private:
    format::Text text_;
    bool valid_{true};
};
bool serialize(Json& json, const Declaration& record);
void totals(Json& json, const format::Totals& totals);
} // namespace dumper::report
