#include "checksum.h"
#include <algorithm>
#include <cstring>
namespace dumper::report {
namespace {
constexpr uint32_t rotate(uint32_t x, unsigned n) { return (x >> n) | (x << (32 - n)); }
constexpr std::array<uint32_t, 64> constants{
    {0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
     0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
     0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
     0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
     0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
     0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
     0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
     0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
     0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
     0xc67178f2}};
} // namespace
void Sha256::block(const unsigned char* p) {
    std::array<uint32_t, 64> w{};
    for (size_t i = 0; i < 16; ++i)
        w[i] = (uint32_t(p[4 * i]) << 24) | (uint32_t(p[4 * i + 1]) << 16) |
               (uint32_t(p[4 * i + 2]) << 8) | p[4 * i + 3];
    for (size_t i = 16; i < 64; ++i) {
        auto a = w[i - 15], b = w[i - 2];
        w[i] = w[i - 16] + (rotate(a, 7) ^ rotate(a, 18) ^ (a >> 3)) + w[i - 7] +
               (rotate(b, 17) ^ rotate(b, 19) ^ (b >> 10));
    }
    auto a = state_[0], b = state_[1], c = state_[2], d = state_[3], e = state_[4], f = state_[5],
         g = state_[6], h = state_[7];
    for (size_t i = 0; i < 64; ++i) {
        uint32_t t = h + (rotate(e, 6) ^ rotate(e, 11) ^ rotate(e, 25)) + ((e & f) ^ (~e & g)) +
                     constants[i] + w[i];
        uint32_t u = (rotate(a, 2) ^ rotate(a, 13) ^ rotate(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g;
        g = f;
        f = e;
        e = d + t;
        d = c;
        c = b;
        b = a;
        a = t + u;
    }
    state_[0] += a;
    state_[1] += b;
    state_[2] += c;
    state_[3] += d;
    state_[4] += e;
    state_[5] += f;
    state_[6] += g;
    state_[7] += h;
}
void Sha256::update(std::string_view bytes) {
    bytes_ += bytes.size();
    while (!bytes.empty()) {
        if (used_ == 0 && bytes.size() >= 64) {
            block(reinterpret_cast<const unsigned char*>(bytes.data()));
            bytes.remove_prefix(64);
            continue;
        }
        auto n = std::min(pending_.size() - used_, bytes.size());
        std::memcpy(pending_.data() + used_, bytes.data(), n);
        used_ += n;
        bytes.remove_prefix(n);
        if (used_ == 64) {
            block(pending_.data());
            used_ = 0;
        }
    }
}
std::string Sha256::hex() const {
    auto copy = *this;
    const uint64_t bits = bytes_ * 8;
    std::array<char, 128> end{};
    end[0] = static_cast<char>(0x80);
    const size_t padding = used_ < 56 ? 56 - used_ : 120 - used_;
    for (size_t i = 0; i < 8; ++i)
        end[padding + i] = static_cast<char>(bits >> (56 - i * 8));
    copy.update(std::string_view(end.data(), padding + 8));
    constexpr char alphabet[] = "0123456789abcdef";
    std::string result;
    result.reserve(64);
    for (uint32_t word : copy.state_)
        for (int shift = 28; shift >= 0; shift -= 4)
            result += alphabet[(word >> shift) & 15];
    return result;
}
std::string Sha256::sum(std::string_view bytes) {
    Sha256 h;
    h.update(bytes);
    return h.hex();
}
} // namespace dumper::report
