#pragma once
#include "core/format.h"
#include <string>
namespace dumper {
struct DumpOptions {
    unsigned timeout_seconds{120};
    bool verbose{};
    std::string process;
    bool translated{};
    unsigned format_seconds{300};
};
enum class State { Failed, TimedOut, Complete, Warnings };
struct Outcome {
    State state{State::Failed};
    std::string stage, reason;
    format::Totals totals;
};
bool dump_runtime(void* handle, const std::string& data_directory, const DumpOptions& options,
                  Outcome* outcome = nullptr);
} // namespace dumper
