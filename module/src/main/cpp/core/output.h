#pragma once
#include <cstdio>
#include <string>
#include <string_view>
namespace dumper {
std::string output_filename(std::string_view process);

class AtomicOutput {
  public:
    explicit AtomicOutput(const std::string& directory, std::string filename = "dump.cs",
                          size_t byte_limit = 1024ULL * 1024 * 1024);
    ~AtomicOutput();
    AtomicOutput(const AtomicOutput&) = delete;
    AtomicOutput& operator=(const AtomicOutput&) = delete;
    bool write(std::string_view data);
    bool commit();
    bool good() const { return stream_ && error_.empty(); }
    const std::string& error() const { return error_; }
    size_t bytes() const { return bytes_; }

  private:
    void fail(std::string_view operation);
    void discard() noexcept;
    int directory_{-1};
    FILE* stream_{};
    std::string filename_, temporary_, error_;
    const size_t byte_limit_;
    size_t bytes_{};
};
} // namespace dumper
