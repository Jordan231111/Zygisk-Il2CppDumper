#pragma once
#include <string>
#include <string_view>
namespace dumper {
// Only an absent override enables the build default. On error return an errno
// value and an empty selection. The caller retains ownership of the directory.
int read_flag(int directory, const char* name, bool& enabled);
int read_targets(int directory, std::string_view build_default, std::string& targets);
bool valid_package(std::string_view value);
// Entries are newline-separated exact package/process names. A trailing :*
// explicitly opts into secondary processes of that package.
bool matches_target(std::string_view process, std::string_view targets);
} // namespace dumper
