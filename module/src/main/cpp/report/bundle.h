#pragma once
#include "../core/output.h"
#include "model.h"
#include <memory>
namespace dumper::report {
// Files in a generation become visible together. Once published they are
// immutable. The legacy alias has a separate publication outcome.
class Bundle {
  public:
    Bundle(const std::string& directory, std::string_view process,
           size_t byte_limit = 1024ULL * 1024 * 1024);
    ~Bundle();
    Bundle(const Bundle&) = delete;
    Bundle& operator=(const Bundle&) = delete;
    bool good() const { return error_.empty() && declarations_ && csharp_; }
    const std::string& error() const { return error_; }
    const std::string& path() const { return published_; }
    bool declaration(const Declaration& record);
    bool raw_record(Json& json);
    bool csharp(std::string_view text);
    bool publish(const format::Totals& totals,
                 std::optional<uint64_t> collection_ms = std::nullopt);

  private:
    bool write(AtomicOutput& file, Sha256& checksum, std::string_view text);
    bool fail(std::string message);
    void discard() noexcept;
    std::string working_, published_, error_, process_;
    std::unique_ptr<AtomicOutput> declarations_, csharp_;
    Sha256 declarations_hash_, csharp_hash_;
    Json record_buffer_;
    size_t limit_, records_{};
    bool accepted_{};
};
} // namespace dumper::report
