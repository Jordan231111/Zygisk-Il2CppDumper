#include "output.h"
#include "../log.h"
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <utility>
namespace dumper {
namespace {
// Leave room for the dot, 10-digit PID, separators, attempt and .tmp.
// Ordinary names escape '~'. Two checksums of the entire suffix reduce
// the chance that different long names will share a filename.
constexpr size_t kFilenameLimit = 232;
std::string compact_name(std::string_view suffix) {
    uint64_t forward = 14695981039346656037ULL, reverse = 5381;
    for (unsigned char c : suffix)
        forward = (forward ^ c) * 1099511628211ULL;
    for (auto i = suffix.rbegin(); i != suffix.rend(); ++i)
        reverse = reverse * 33 + static_cast<unsigned char>(*i);
    std::string result = "dump-~";
    for (auto value : {forward, reverse})
        for (int shift = 60; shift >= 0; shift -= 4)
            result += "0123456789abcdef"[(value >> shift) & 15];
    return result + ".cs";
}
} // namespace
std::string output_filename(std::string_view process) {
    const auto colon = process.find(':');
    if (colon == std::string_view::npos)
        return "dump.cs";
    // Preserve distinct process suffixes, including dots versus underscores.
    // Escape the escape character too, so a literal "%2F" cannot alias "/".
    constexpr char hex[] = "0123456789ABCDEF";
    std::string filename = "dump-";
    const auto suffix = process.substr(colon + 1);
    for (unsigned char c : suffix) {
        if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') ||
            c == '_' || c == '.' || c == '-') {
            filename += static_cast<char>(c);
        } else {
            filename += '%';
            filename += hex[c >> 4];
            filename += hex[c & 15];
        }
        if (filename.size() > kFilenameLimit - 3)
            return compact_name(suffix);
    }
    filename += ".cs";
    return filename;
}

void AtomicOutput::fail(std::string_view operation) {
    const int code = errno;
    if (error_.empty())
        error_ = std::string(operation) + ": " + std::strerror(code);
}
AtomicOutput::AtomicOutput(const std::string& directory, std::string filename, size_t byte_limit)
    : filename_(std::move(filename)), byte_limit_(byte_limit) {
    struct Guard {
        AtomicOutput& output;
        bool active{true};
        ~Guard() {
            if (active)
                output.discard();
        }
    } guard{*this};
    if (directory.empty() || directory.find('\0') != std::string::npos) {
        error_ = "invalid output directory";
        return;
    }
    if (filename_.empty() ||
        filename_.find_first_of(std::string_view("/\0", 2)) != std::string::npos ||
        filename_ == "." || filename_ == "..") {
        error_ = "invalid output filename";
        return;
    }
    directory_ = open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (directory_ < 0) {
        fail("open output directory");
        return;
    }
    for (unsigned attempt = 0; attempt < 32; ++attempt) {
        temporary_ = "." + filename_ + "." + std::to_string(getpid()) + "." +
                     std::to_string(attempt) + ".tmp";
        const int fd = openat(directory_, temporary_.c_str(),
                              O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd >= 0) {
            stream_ = fdopen(fd, "wb");
            if (!stream_) {
                const int failure = errno;
                close(fd);
                if (unlinkat(directory_, temporary_.c_str(), 0) != 0 && errno != ENOENT)
                    LOGW("stage=output cleanup_failed=%s errno=%d", temporary_.c_str(), errno);
                temporary_.clear();
                errno = failure;
                fail("fdopen output");
            }
            guard.active = stream_ == nullptr;
            return;
        }
        if (errno != EEXIST) {
            temporary_.clear();
            fail("create output");
            return;
        }
        temporary_.clear(); // An allocation failure must never unlink another writer's file.
    }
    temporary_.clear(); // None of the existing files belong to this writer.
    fail("create unique output");
}
AtomicOutput::~AtomicOutput() { discard(); }
void AtomicOutput::discard() noexcept {
    if (stream_) {
        if (fclose(stream_) != 0)
            LOGW("stage=output cleanup_close_failed errno=%d", errno);
        stream_ = nullptr;
    }
    if (!temporary_.empty() && directory_ >= 0) {
        if (unlinkat(directory_, temporary_.c_str(), 0) != 0 && errno != ENOENT)
            LOGW("stage=output cleanup_failed=%s errno=%d", temporary_.c_str(), errno);
        temporary_.clear();
    }
    if (directory_ >= 0) {
        if (close(directory_) != 0)
            LOGW("stage=output cleanup_directory_close_failed errno=%d", errno);
        directory_ = -1;
    }
}
bool AtomicOutput::write(std::string_view data) {
    if (!good())
        return false;
    if (data.size() > byte_limit_ - bytes_) {
        error_ = "output size limit exceeded";
        return false;
    }
    if (data.empty())
        return true;
    if (fwrite(data.data(), 1, data.size(), stream_) != data.size() || ferror(stream_)) {
        fail("write output");
        return false;
    }
    bytes_ += data.size();
    return true;
}
bool AtomicOutput::commit() {
    if (!good())
        return false;
    if (fflush(stream_) != 0 || ferror(stream_) || fsync(fileno(stream_)) != 0) {
        fail("flush output");
        return false;
    }
    const int result = fclose(stream_);
    stream_ = nullptr;
    if (result != 0) {
        fail("close output");
        return false;
    }
    if (renameat(directory_, temporary_.c_str(), directory_, filename_.c_str()) != 0) {
        fail("publish output");
        return false;
    }
    temporary_.clear();
    return true;
}
} // namespace dumper
