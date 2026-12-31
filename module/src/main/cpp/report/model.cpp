#include "model.h"
namespace dumper::report {
Identity::Identity(std::string_view owner, std::string_view kind, std::string_view name) {
    add(owner);
    add(kind);
    add(name);
}
void Identity::add(std::string_view part) {
    digest_.update(std::to_string(part.size()));
    digest_.update(":");
    digest_.update(part);
}
void Json::string(std::string_view value) {
    if (!format::valid_utf8(value)) {
        valid_ = false;
        return;
    }
    constexpr char hex[] = "0123456789abcdef";
    text_ << '"';
    size_t start = 0;
    for (size_t index = 0; index < value.size(); ++index) {
        const auto c = static_cast<unsigned char>(value[index]);
        if (c >= 32 && c != '"' && c != '\\')
            continue;
        text_ << value.substr(start, index - start);
        if (c == '"' || c == '\\') {
            text_ << '\\';
            text_ << static_cast<char>(c);
        } else {
            text_ << "\\u00";
            text_ << hex[c >> 4] << hex[c & 15];
        }
        if (!text_)
            return;
        start = index + 1;
    }
    text_ << value.substr(start);
    text_ << '"';
}
void Json::key(std::string_view value) {
    string(value);
    text_ << ':';
}
void Json::optional(std::optional<uint64_t> value, bool hexadecimal) {
    if (!value) {
        raw("null");
        return;
    }
    if (hexadecimal) {
        raw("\"0x");
        text_.hex(*value);
        raw("\"");
    } else
        number(*value);
}
bool serialize(Json& j, const Declaration& r) {
    j.raw("{\"kind\":");
    j.string(r.kind);
    for (const auto& pair : {std::pair{"id", r.id},
                             {"owner", r.owner},
                             {"owner_key", r.owner_key},
                             {"name", r.name},
                             {"type", r.type},
                             {"csharp", r.csharp},
                             {"category", r.category},
                             {"namespace", r.space},
                             {"source", r.source},
                             {"key", std::string_view(r.key)},
                             {"reason", std::string_view(r.reason)}}) {
        j.raw(",");
        j.key(pair.first);
        j.string(pair.second);
    }
    j.raw(",\"name_state\":");
    j.string(r.name_state);
    j.raw(",\"type_state\":");
    j.string(r.type_state);
    if (r.kind == "property") {
        j.raw(",\"declaration_flags\":");
        j.optional(r.declaration_flags);
    }
    j.raw(",\"flags\":");
    if (r.kind == "property")
        j.optional(r.raw_flags);
    else if (r.has_flags)
        j.number(r.flags);
    else
        j.raw("null");
    j.raw(",\"implementation_flags\":");
    if (r.kind == "method")
        j.number(r.implementation);
    else
        j.raw("null");
    if (r.kind == "type" || r.kind == "method") {
        j.raw(",\"generic\":{\"is_generic\":");
        j.raw(r.is_generic ? (*r.is_generic ? "true" : "false") : "null");
        j.raw(",\"is_inflated\":");
        j.raw(r.is_inflated ? (*r.is_inflated ? "true" : "false") : "null");
        j.raw(",\"parameters_state\":\"not-collected\",\"arguments_state\":\"not-collected\","
              "\"constraints_state\":\"not-collected\"}");
    }
    j.raw(",\"token\":");
    j.optional(r.token);
    j.raw(",\"offset\":");
    j.optional(r.offset, true);
    j.raw(",\"va\":");
    j.optional(r.va, true);
    j.raw(",\"rva\":");
    j.optional(r.rva, true);
    j.raw(",\"file_offset\":");
    j.optional(r.file_offset, true);
    j.raw(",\"module\":");
    j.string(r.module);
    j.raw(",\"isa\":");
    j.string(r.isa);
    if (r.kind == "module") {
        j.raw(",\"module_path\":");
        j.string(r.module_path);
        j.raw(",\"load_bias\":");
        j.optional(r.load_bias, true);
        j.raw(",\"machine\":");
        j.optional(r.machine);
        j.raw(",\"segments\":[");
        bool first_segment = true;
        for (const auto& segment : r.segments) {
            if (!first_segment)
                j.raw(",");
            first_segment = false;
            j.raw("{\"kind\":");
            j.number(segment.kind);
            j.raw(",\"flags\":");
            j.number(segment.flags);
            j.raw(",\"offset\":");
            j.optional(segment.offset, true);
            j.raw(",\"vaddr\":");
            j.optional(segment.vaddr, true);
            j.raw(",\"file_size\":");
            j.optional(segment.file_size, true);
            j.raw(",\"memory_size\":");
            j.optional(segment.memory_size, true);
            j.raw("}");
        }
        j.raw("]");
    }
    j.raw(",\"parameter_count\":");
    j.optional(r.count);
    j.raw(",\"index\":");
    j.optional(r.index);
    j.raw(",\"getter_flags\":");
    j.optional(r.getter);
    j.raw(",\"setter_flags\":");
    j.optional(r.setter);
    j.raw(",\"byref\":");
    j.raw(r.byref ? (*r.byref ? "true" : "false") : "null");
    j.raw(",\"declaring_type\":");
    j.string(r.declaring);
    j.raw(",\"raw_name\":");
    j.string(r.raw_name);
    j.raw(",\"declaring_names\":[");
    bool first = true;
    for (const auto& name : r.declaring_names) {
        if (!first)
            j.raw(",");
        first = false;
        j.string(name);
    }
    j.raw("]");
    j.raw(",\"parent_type\":");
    j.string(r.parent);
    j.raw(",\"enum_storage\":");
    j.string(r.underlying);
    j.raw(",\"interfaces\":[");
    first = true;
    for (auto value : r.interfaces) {
        if (!first)
            j.raw(",");
        first = false;
        j.string(value);
    }
    j.raw("],\"parameters\":[");
    first = true;
    for (const auto& p : r.parameters) {
        if (!first)
            j.raw(",");
        first = false;
        j.raw("{\"name\":");
        j.string(p.name);
        j.raw(",\"type\":");
        j.string(p.type);
        j.raw(",\"name_state\":");
        j.string(p.name_state);
        j.raw(",\"type_state\":");
        j.string(p.type_state);
        j.raw(",\"flags\":");
        if (p.has_flags)
            j.number(p.flags);
        else
            j.raw("null");
        j.raw(",\"byref\":");
        j.raw(p.byref ? (*p.byref ? "true" : "false") : "null");
        j.raw(",\"default_state\":");
        j.string(!p.has_flags ? "unknown" : (p.flags & 0x1000U) ? "unavailable" : "not-applicable");
        j.raw("}");
    }
    j.raw("]");
    j.raw(",\"value\":{\"state\":");
    j.string(r.value.state);
    j.raw(",\"type\":");
    j.string(r.value.type);
    j.raw(",\"literal\":");
    j.string(r.value.literal);
    j.raw(",\"data\":");
    j.string(r.value.data);
    j.raw(",\"encoding\":");
    j.string(r.value.encoding);
    j.raw("}}\n");
    return j.good();
}
void totals(Json& j, const format::Totals& t) {
    j.raw("{");
    bool first = true;
#define COUNT(n)                                                                                   \
    if (!first)                                                                                    \
        j.raw(",");                                                                                \
    first = false;                                                                                 \
    j.key(#n);                                                                                     \
    j.number(t.n)
    COUNT(classes);
    COUNT(fields);
    COUNT(properties);
    COUNT(methods);
    COUNT(missing_names);
    COUNT(unreadable_names);
    COUNT(repaired_names);
    COUNT(missing_types);
    COUNT(unavailable_values);
    COUNT(incomplete_properties);
    COUNT(incomplete_generics);
    COUNT(incomplete_owners);
    COUNT(missing_parameters);
    COUNT(missing_va);
    COUNT(missing_rva);
    COUNT(partial_addresses);
    COUNT(empty_images);
#undef COUNT
    j.raw("}");
}
} // namespace dumper::report
