#include "target.h"
#include <array>
#include <cerrno>
#include <cstdint>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace dumper {
namespace {
constexpr size_t kMaxTargetBytes = 4096;
bool letter(char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_'; }
bool digit(char c) { return c >= '0' && c <= '9'; }
} // namespace
int read_flag(int directory, const char* name, bool& enabled) {
    enabled = false;
    if (directory < 0)
        return EBADF;
    struct stat info{};
    if (fstatat(directory, name, &info, AT_SYMLINK_NOFOLLOW) != 0)
        return errno == ENOENT ? 0 : errno;
    if (!S_ISREG(info.st_mode) || info.st_size != 0)
        return EINVAL;
    enabled = true;
    return 0;
}
int read_targets(int directory, std::string_view build_default, std::string& targets) {
    targets.clear();
    if (directory < 0)
        return EBADF;
    const int fd = openat(directory, "targets.txt", O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) {
        if (errno != ENOENT)
            return errno;
        targets = build_default;
        return 0;
    }
    struct File {
        int value;
        ~File() { close(value); }
    } file{fd};
    struct stat status{};
    if (fstat(fd, &status) != 0)
        return errno;
    if (!S_ISREG(status.st_mode) || status.st_size < 0)
        return EINVAL;
    if (static_cast<uint64_t>(status.st_size) > kMaxTargetBytes)
        return EFBIG;
    std::array<char, kMaxTargetBytes + 1> buffer;
    ssize_t count;
    do {
        count = read(fd, buffer.data(), buffer.size());
    } while (count < 0 && errno == EINTR);
    if (count < 0)
        return errno;
    // Never interpret the prefix of an incomplete line as a different package.
    if (count != status.st_size)
        return EIO;
    targets.assign(buffer.data(), static_cast<size_t>(count));
    return 0;
}
bool valid_package(std::string_view value) {
    bool start = true, dotted = false;
    for (char c : value) {
        if (c == '.') {
            if (start)
                return false;
            start = true;
            dotted = true;
        } else {
            if (!(letter(c) || (!start && digit(c))))
                return false;
            start = false;
        }
    }
    return dotted && !start;
}
bool matches_target(std::string_view process, std::string_view targets) {
    if (process.empty() || targets.size() > kMaxTargetBytes)
        return false;
    while (!targets.empty()) {
        const auto end = targets.find('\n');
        auto entry = targets.substr(0, end);
        if (!entry.empty() && entry.back() == '\r')
            entry.remove_suffix(1);
        const auto colon = entry.find(':');
        const auto package = entry.substr(0, colon);
        if (valid_package(package)) {
            if (entry == process)
                return true;
            if (colon != std::string_view::npos && entry.substr(colon) == ":*" &&
                (process == package ||
                 (process.size() > package.size() + 1 && process.starts_with(package) &&
                  process[package.size()] == ':')))
                return true;
        }
        if (end == std::string_view::npos)
            break;
        targets.remove_prefix(end + 1);
    }
    return false;
}
} // namespace dumper
