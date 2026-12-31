#pragma once
#include <cstdint>
namespace dumper {
constexpr uint32_t kLegacyBridgeMagic = 0x494c3244;
constexpr uint32_t kBridgeMagic = 0x494c3245;
constexpr uint32_t kBridgeVerbose = 1, kBridgeStructured = 2;
struct LegacyBridgeRequest {
    uint32_t magic;
    const char* directory;
    const char* process;
    uint32_t timeout;
    uint32_t verbose;
};
struct BridgeRequest {
    uint32_t magic;
    uint32_t bytes;
    const char* directory;
    const char* process;
    uint32_t timeout;
    uint32_t flags;
};
} // namespace dumper
