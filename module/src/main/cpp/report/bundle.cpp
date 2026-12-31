#include "bundle.h"
#include "../log.h"
#include <cerrno>
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#ifndef DUMPER_VERSION
#define DUMPER_VERSION "development"
#endif
namespace dumper::report {
namespace {
const char* abi() {
#if defined(__aarch64__)
    return "arm64-v8a";
#elif defined(__arm__)
    return "armeabi-v7a";
#elif defined(__x86_64__)
    return "x86_64";
#elif defined(__i386__)
    return "x86";
#else
    return "unknown";
#endif
}
} // namespace
bool Bundle::fail(std::string message) {
    if (error_.empty())
        error_ = std::move(message);
    return false;
}
Bundle::Bundle(const std::string& directory, std::string_view process, size_t byte_limit)
    : limit_(byte_limit) {
    struct Guard {
        Bundle& bundle;
        bool active{true};
        ~Guard() {
            if (active)
                bundle.discard();
        }
    } guard{*this};
    if (directory.empty() || directory.find('\0') != std::string::npos) {
        fail("invalid report directory");
        return;
    }
    if (process.size() > 4096) {
        fail("report process name limit exceeded");
        return;
    }
    process_ = process;
    const auto base = directory + "/reports";
    if (mkdir(base.c_str(), 0700) != 0 && errno != EEXIST) {
        fail("create reports directory");
        return;
    }
    int fd = open(base.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) {
        fail("invalid reports directory");
        return;
    }
    close(fd);
    auto id = std::to_string(getpid()) + "-" +
              std::to_string(std::chrono::system_clock::now().time_since_epoch().count()) + "-" +
              Sha256::sum(process).substr(0, 12);
    auto temporary = base + "/.pending-" + id + "-XXXXXX";
    if (!mkdtemp(temporary.data())) {
        fail("create report generation");
        return;
    }
    working_ = std::move(temporary);
    published_ = base + "/run-" + id + "-" + working_.substr(working_.size() - 6);
    declarations_ = std::make_unique<AtomicOutput>(working_, "declarations.jsonl", limit_);
    csharp_ = std::make_unique<AtomicOutput>(working_, "dump.cs", limit_);
    if (!declarations_->good() || !csharp_->good()) {
        fail("open report files");
        return;
    }
    format::escape_name(process_);
    Json header;
    header.raw("{\"kind\":\"report\",\"schema\":1,\"tool_version\":");
    header.string(DUMPER_VERSION);
    header.raw(",\"process\":");
    header.string(process_);
    header.raw(",\"abi\":");
    header.string(abi());
    header.raw(",\"pointer_bits\":");
    header.number(sizeof(uintptr_t) * 8);
    header.raw(",\"name_encoding\":\"byte-escaped-v1\",\"contract\":\"runtime-declarations/1\"}\n");
    raw_record(header);
    guard.active = !good();
}
Bundle::~Bundle() { discard(); }
void Bundle::discard() noexcept {
    declarations_.reset();
    csharp_.reset();
    if (accepted_ || working_.empty())
        return;
    const int directory = open(working_.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (directory >= 0) {
        for (const char* file :
             {"dump.cs", "declarations.jsonl", "manifest.json", "diagnostics.json"})
            if (unlinkat(directory, file, 0) != 0 && errno != ENOENT)
                LOGW("stage=report cleanup_failed=%s errno=%d", file, errno);
        close(directory);
    } else
        LOGW("stage=report cleanup_open_failed errno=%d", errno);
    if (rmdir(working_.c_str()) != 0 && errno != ENOENT)
        LOGW("stage=report cleanup_directory_failed=%s errno=%d", working_.c_str(), errno);
    else
        working_.clear();
}
bool Bundle::write(AtomicOutput& file, Sha256& checksum, std::string_view text) {
    if (!good())
        return false;
    const size_t used = declarations_->bytes() + csharp_->bytes();
    if (used > limit_ || text.size() > limit_ - used)
        return fail("report byte budget exceeded");
    if (!file.write(text))
        return fail(file.error().empty() ? "report file closed" : file.error());
    checksum.update(text);
    return true;
}
bool Bundle::raw_record(Json& json) {
    if (!good())
        return false;
    if (!json.good())
        return fail("invalid UTF-8 or oversized report record");
    if (!write(*declarations_, declarations_hash_, json.view()))
        return false;
    ++records_;
    return true;
}
bool Bundle::declaration(const Declaration& record) {
    if (!good())
        return false;
    record_buffer_.clear();
    if (!serialize(record_buffer_, record))
        return fail("invalid declaration serialization");
    return raw_record(record_buffer_);
}
bool Bundle::csharp(std::string_view text) { return good() && write(*csharp_, csharp_hash_, text); }
bool Bundle::publish(const format::Totals& counts, std::optional<uint64_t> collection_ms) {
    if (!good())
        return false;
    Json end;
    end.raw("{\"kind\":\"end\",\"status\":");
    end.string("complete-with-warnings");
    end.raw(",\"legacy_status\":");
    end.string(counts.warnings() ? "complete-with-warnings" : "complete");
    end.raw(",\"counts\":");
    totals(end, counts);
    end.raw("}\n");
    if (!raw_record(end))
        return false;
    if (!declarations_->commit() || !csharp_->commit())
        return fail("commit report contents");
    Json diagnostics;
    diagnostics.raw("{\"schema\":1,\"counts\":");
    totals(diagnostics, counts);
    diagnostics.raw(",\"unavailable\":[\"original-method-bodies\"],\"not_collected\":[\"general-"
                    "attributes\",\"generic-"
                    "constraints\",\"complete-generic-arguments\"],"
                    "\"scope\":\"available runtime declarations; runtime objects can change during "
                    "collection\"}\n");
    const auto used = declarations_->bytes() + csharp_->bytes();
    if (used > limit_ || diagnostics.view().size() > limit_ - used)
        return fail("report byte budget exceeded");
    AtomicOutput diagnostic(working_, "diagnostics.json", 64 * 1024);
    if (!diagnostics.good() || !diagnostic.write(diagnostics.view()) || !diagnostic.commit())
        return fail("publish report diagnostics");
    Json manifest;
    manifest.raw("{\"schema\":1,\"tool_version\":");
    manifest.string(DUMPER_VERSION);
    manifest.raw(",\"status\":\"complete-with-warnings\",\"legacy_status\":");
    manifest.string(counts.warnings() ? "complete-with-warnings" : "complete");
    manifest.raw(",\"process\":");
    manifest.string(process_);
    manifest.raw(",\"records\":");
    manifest.number(records_);
    manifest.raw(",\"collection_ms\":");
    manifest.optional(collection_ms);
    manifest.raw(",\"counts\":");
    totals(manifest, counts);
    manifest.raw(",\"files\":{\"dump.cs\":{\"bytes\":");
    manifest.number(csharp_->bytes());
    manifest.raw(",\"sha256\":");
    manifest.string(csharp_hash_.hex());
    manifest.raw("},\"declarations.jsonl\":{\"bytes\":");
    manifest.number(declarations_->bytes());
    manifest.raw(",\"sha256\":");
    manifest.string(declarations_hash_.hex());
    manifest.raw("},\"diagnostics.json\":{\"bytes\":");
    manifest.number(diagnostics.view().size());
    manifest.raw(",\"sha256\":");
    manifest.string(Sha256::sum(diagnostics.view()));
    manifest.raw("}},\"compatibility_alias\":\"outside this generation\"}\n");
    if (manifest.view().size() > limit_ - used - diagnostics.view().size())
        return fail("report byte budget exceeded");
    AtomicOutput marker(working_, "manifest.json", 64 * 1024);
    if (!manifest.good() || !marker.write(manifest.view()) || !marker.commit())
        return fail("publish report manifest");
    struct stat status{};
    if (lstat(published_.c_str(), &status) == 0 || errno != ENOENT)
        return fail("report generation already exists");
    if (rename(working_.c_str(), published_.c_str()) != 0)
        return fail("publish report generation");
    accepted_ = true;
    return true;
}
} // namespace dumper::report
