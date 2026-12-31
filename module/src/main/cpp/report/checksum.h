#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
namespace dumper::report {
class Sha256 {
  public:
    void update(std::string_view bytes);
    std::string hex() const;
    static std::string sum(std::string_view bytes);

  private:
    void block(const unsigned char* bytes);
    std::array<uint32_t, 8> state_{{0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f,
                                    0x9b05688c, 0x1f83d9ab, 0x5be0cd19}};
    std::array<unsigned char, 64> pending_{};
    uint64_t bytes_{};
    size_t used_{};
};
} // namespace dumper::report
